'use strict';
/*
 * Streaming VCDIFF (xdelta3) decoder for large patches on memory-limited
 * devices (iOS Safari). Never holds source, patch, or output in full:
 *  - patch is read sequentially in chunks,
 *  - source is read by random access (File.slice) with a small chunk cache,
 *  - each target window (<= 8 MiB for xdelta3 defaults) is decoded,
 *    Adler-32 verified, then written out before the next window starts.
 * Output goes to OPFS via a sync access handle (worker-only API, the only
 * OPFS write path on Safari < 26; still the fastest on Safari 26).
 *
 * Supports: default RFC 3284 code table, VCD_SOURCE windows, Adler-32
 * window checksums, app header. Rejects with a clear error: secondary
 * compression, custom code tables, VCD_TARGET windows (xdelta3 itself
 * does not produce those).
 */

// ---------- default code table (RFC 3284, as built by xdelta3) ----------
const NOOP = 0, ADD = 1, RUN = 2, CPY = 3; // CPY + mode
const CODE_TABLE = (() => {
  const tbl = [];
  tbl.push({ t1: RUN, s1: 0, t2: NOOP, s2: 0 });
  tbl.push({ t1: ADD, s1: 0, t2: NOOP, s2: 0 });
  for (let s = 1; s <= 17; s++) tbl.push({ t1: ADD, s1: s, t2: NOOP, s2: 0 });
  const modes = 9, MIN_MATCH = 4;
  for (let mode = 0; mode < modes; mode++) {
    tbl.push({ t1: CPY + mode, s1: 0, t2: NOOP, s2: 0 });
    for (let s = MIN_MATCH; s < MIN_MATCH + 15; s++)
      tbl.push({ t1: CPY + mode, s1: s, t2: NOOP, s2: 0 });
  }
  for (let mode = 0; mode < modes; mode++) {
    const max = mode < 6 ? 6 : 4;
    for (let s1 = 1; s1 <= 4; s1++)
      for (let s2 = MIN_MATCH; s2 <= max; s2++)
        tbl.push({ t1: ADD, s1, t2: CPY + mode, s2 });
  }
  for (let mode = 0; mode < modes; mode++) {
    for (let s1 = MIN_MATCH; s1 <= 4; s1++)
      tbl.push({ t1: CPY + mode, s1, t2: ADD, s2: 1 });
  }
  if (tbl.length !== 256) throw new Error('code table build error: ' + tbl.length);
  return tbl;
})();

// ---------- Adler-32 ----------
function adler32(buf, len) {
  let a = 1, b = 0;
  const MOD = 65521, NMAX = 5552;
  let i = 0;
  while (i < len) {
    const end = Math.min(i + NMAX, len);
    for (; i < end; i++) { a += buf[i]; b += a; }
    a %= MOD; b %= MOD;
  }
  return ((b << 16) | a) >>> 0;
}

// ---------- sequential patch reader ----------
class PatchReader {
  constructor(file) {
    this.file = file;
    this.size = file.size;
    this.pos = 0;          // next byte to consume from buffer
    this.buf = new Uint8Array(0);
    this.bufStart = 0;     // file offset of buf[0]
    this.filePos = 0;      // next file offset to read
  }
  get offset() { return this.bufStart + this.pos; }
  async _fill(minBytes) {
    while (this.buf.length - this.pos < minBytes) {
      if (this.filePos >= this.size) return false;
      const want = Math.max(4 * 1024 * 1024, minBytes - (this.buf.length - this.pos));
      const end = Math.min(this.filePos + want, this.size);
      const chunk = new Uint8Array(await this.file.slice(this.filePos, end).arrayBuffer());
      this.filePos = end;
      if (this.pos > 0) { // drop consumed prefix
        this.buf = this.buf.subarray(this.pos);
        this.bufStart += this.pos;
        this.pos = 0;
      }
      if (this.buf.length === 0) { this.buf = chunk; }
      else {
        const merged = new Uint8Array(this.buf.length + chunk.length);
        merged.set(this.buf, 0); merged.set(chunk, this.buf.length);
        this.buf = merged;
      }
    }
    return true;
  }
  async byte() {
    if (!(await this._fill(1))) throw new Error('unexpected end of patch file');
    return this.buf[this.pos++];
  }
  async varint() {
    let val = 0;
    for (;;) {
      const b = await this.byte();
      val = val * 128 + (b & 0x7f);
      if (val > Number.MAX_SAFE_INTEGER) throw new Error('varint too large in patch');
      if (!(b & 0x80)) return val;
    }
  }
  async bytes(n) {
    if (n === 0) return new Uint8Array(0);
    if (!(await this._fill(n))) throw new Error('unexpected end of patch file');
    const out = this.buf.subarray(this.pos, this.pos + n);
    this.pos += n;
    return out;
  }
  async atEnd() {
    return (await this._fill(1)) === false;
  }
}

// ---------- source random access with chunk cache ----------
class SourceReader {
  constructor(file) {
    this.file = file;
    this.size = file.size;
    this.cache = []; // [{start, data}] most-recent last, max 2 x 4 MiB
  }
  async readInto(dest, destOff, fileOff, len) {
    let done = 0;
    while (done < len) {
      const at = fileOff + done;
      let hit = null;
      for (const c of this.cache) {
        if (at >= c.start && at < c.start + c.data.length) { hit = c; break; }
      }
      if (!hit) {
        const start = Math.floor(at / (4 * 1024 * 1024)) * 4 * 1024 * 1024;
        const end = Math.min(start + 4 * 1024 * 1024, this.size);
        if (at >= this.size) throw new Error('copy reads past end of source file (wrong source?)');
        const data = new Uint8Array(await this.file.slice(start, end).arrayBuffer());
        hit = { start, data };
        this.cache.push(hit);
        if (this.cache.length > 2) this.cache.shift();
      }
      const avail = Math.min(hit.start + hit.data.length - at, len - done);
      dest.set(hit.data.subarray(at - hit.start, at - hit.start + avail), destOff + done);
      done += avail;
    }
  }
}

// ---------- decoder core ----------
// sink: { write(Uint8Array) -> Promise|void }
// hooks: { progress(patchFrac, outBytes), cancelled() -> bool }
async function decodeXdelta(sourceFile, patchFile, sink, hooks) {
  const patch = new PatchReader(patchFile);
  const source = new SourceReader(sourceFile);

  const magic = await patch.bytes(4);
  if (magic[0] !== 0xd6 || magic[1] !== 0xc3 || magic[2] !== 0xc4 || magic[3] !== 0x00)
    throw new Error('not an xdelta/VCDIFF patch file (bad magic)');
  const hdrInd = await patch.byte();
  if (hdrInd & ~0x07) throw new Error('unrecognized patch header flags');
  if (hdrInd & 0x01)
    throw new Error('this patch uses secondary compression, which this patcher does not support');
  if (hdrInd & 0x02)
    throw new Error('this patch uses a custom code table, which this patcher does not support');
  let appHeader = '';
  if (hdrInd & 0x04) {
    const len = await patch.varint();
    const raw = await patch.bytes(len);
    appHeader = new TextDecoder().decode(raw);
  }

  let outBytes = 0;
  let windowNum = 0;
  while (!(await patch.atEnd())) {
    if (hooks && hooks.cancelled && hooks.cancelled()) throw new Error('cancelled');
    const winInd = await patch.byte();
    if (winInd & ~0x07) throw new Error('unrecognized window flags in patch');
    if (winInd & 0x02) throw new Error('VCD_TARGET windows are not supported');
    let copyLen = 0, copyOff = 0;
    if (winInd & 0x01) {
      copyLen = await patch.varint();
      copyOff = await patch.varint();
      if (copyOff + copyLen > source.size)
        throw new Error('patch expects a larger source file than the one selected ' +
          '(needs at least ' + (copyOff + copyLen) + ' bytes, selected file is ' +
          source.size + ' bytes). Wrong source file for this patch?');
    }
    await patch.varint(); // delta encoding length (redundant, not needed)
    const tgtLen = await patch.varint();
    if (tgtLen > 64 * 1024 * 1024) throw new Error('target window too large: ' + tgtLen);
    const delInd = await patch.byte();
    if (delInd !== 0)
      throw new Error('this patch uses secondary compression, which this patcher does not support');
    const dataLen = await patch.varint();
    const instLen = await patch.varint();
    const addrLen = await patch.varint();
    let expectedAdler = null;
    if (winInd & 0x04) {
      const c = await patch.bytes(4);
      expectedAdler = ((c[0] << 24) | (c[1] << 16) | (c[2] << 8) | c[3]) >>> 0;
    }
    const data = await patch.bytes(dataLen);
    const inst = await patch.bytes(instLen);
    const addr = await patch.bytes(addrLen);

    const out = new Uint8Array(tgtLen);
    let outPos = 0, dataPos = 0, instPos = 0, addrPos = 0;
    const near = new Float64Array(4);
    const same = new Float64Array(3 * 256);
    let nextSlot = 0;

    const readInstVarint = () => {
      let val = 0;
      for (;;) {
        if (instPos >= inst.length) throw new Error('instruction section overrun');
        const b = inst[instPos++];
        val = val * 128 + (b & 0x7f);
        if (!(b & 0x80)) return val;
      }
    };
    const readAddrVarint = () => {
      let val = 0;
      for (;;) {
        if (addrPos >= addr.length) throw new Error('address section overrun');
        const b = addr[addrPos++];
        val = val * 128 + (b & 0x7f);
        if (!(b & 0x80)) return val;
      }
    };

    while (outPos < tgtLen) {
      if (instPos >= inst.length) throw new Error('ran out of instructions in window ' + windowNum);
      const entry = CODE_TABLE[inst[instPos++]];
      for (let half = 0; half < 2; half++) {
        const type = half === 0 ? entry.t1 : entry.t2;
        let size = half === 0 ? entry.s1 : entry.s2;
        if (type === NOOP) continue;
        if (size === 0) size = readInstVarint();
        if (outPos + size > tgtLen) throw new Error('instruction overruns target window');
        if (type === ADD) {
          if (dataPos + size > data.length) throw new Error('data section overrun');
          out.set(data.subarray(dataPos, dataPos + size), outPos);
          dataPos += size;
          outPos += size;
        } else if (type === RUN) {
          if (dataPos >= data.length) throw new Error('data section overrun');
          out.fill(data[dataPos++], outPos, outPos + size);
          outPos += size;
        } else { // COPY, type = CPY + mode
          const mode = type - CPY;
          let address;
          if (mode === 0) address = readAddrVarint();                    // SELF
          else if (mode === 1) address = (copyLen + outPos) - readAddrVarint(); // HERE
          else if (mode < 6) address = near[mode - 2] + readAddrVarint();       // NEAR
          else {                                                          // SAME
            if (addrPos >= addr.length) throw new Error('address section overrun');
            address = same[(mode - 6) * 256 + addr[addrPos++]];
          }
          near[nextSlot] = address;
          nextSlot = (nextSlot + 1) % 4;
          same[address % (3 * 256)] = address;
          if (address < 0 || address >= copyLen + outPos)
            throw new Error('copy address out of bounds in window ' + windowNum +
              ' (wrong source file for this patch?)');
          let remaining = size;
          let srcAddr = address;
          let dst = outPos;
          if (srcAddr < copyLen) {
            const fromSource = Math.min(remaining, copyLen - srcAddr);
            await source.readInto(out, dst, copyOff + srcAddr, fromSource);
            srcAddr += fromSource; dst += fromSource; remaining -= fromSource;
          }
          // remainder copies from already-produced target bytes (may overlap)
          while (remaining-- > 0) {
            out[dst++] = out[srcAddr - copyLen];
            srcAddr++;
          }
          outPos += size;
        }
      }
    }

    if (expectedAdler !== null) {
      const actual = adler32(out, tgtLen);
      if (actual !== expectedAdler)
        throw new Error('checksum mismatch in window ' + windowNum +
          ' — the selected source file does not match this patch. ' +
          'Check you picked the right source (see the size/MD5 table) and that the patch download is complete.');
    }
    await sink.write(out);
    outBytes += tgtLen;
    windowNum++;
    if (hooks && hooks.progress)
      hooks.progress(Math.min(1, patch.offset / patch.size), outBytes);
  }
  return { outBytes, appHeader, windows: windowNum };
}

// ---------- worker host (browser only) ----------
if (typeof self !== 'undefined' && typeof window === 'undefined' &&
    typeof self.postMessage === 'function' && typeof module === 'undefined') {
  let cancelled = false;
  self.onmessage = async (ev) => {
    const msg = ev.data;
    if (msg.type === 'cancel') { cancelled = true; return; }
    if (msg.type !== 'start') return;
    cancelled = false;
    const { sourceFile, patchFile, outName } = msg;
    let syncHandle = null, writable = null, opfsName = null;
    try {
      // Prefer OPFS sync access handle (disk-backed, no RAM blowup).
      let sink;
      let mode = 'opfs-sync';
      try {
        const root = await navigator.storage.getDirectory();
        opfsName = outName;
        const fh = await root.getFileHandle(opfsName, { create: true });
        if (fh.createSyncAccessHandle) {
          syncHandle = await fh.createSyncAccessHandle();
          syncHandle.truncate(0);
          let writePos = 0, sinceFlush = 0;
          sink = {
            write(buf) {
              syncHandle.write(buf, { at: writePos });
              writePos += buf.length;
              sinceFlush += buf.length;
              if (sinceFlush >= 64 * 1024 * 1024) { syncHandle.flush(); sinceFlush = 0; }
            }
          };
        } else if (fh.createWritable) {
          mode = 'opfs-writable';
          writable = await fh.createWritable();
          sink = { write: (buf) => writable.write(buf) };
        } else {
          throw new Error('OPFS write APIs unavailable');
        }
      } catch (opfsErr) {
        // Last resort: stream chunks back to the page as Blob parts.
        // Blob storage may be memory-backed on iOS, so warn loudly.
        mode = 'blob-parts';
        self.postMessage({ type: 'warning', message:
          'On-device file storage (OPFS) is unavailable in this browser (' +
          opfsErr.message + '). Falling back to in-memory assembly, which may ' +
          'crash on large files. Try Safari (not Private Browsing) instead.' });
        sink = {
          write(buf) {
            const copy = buf.slice();
            self.postMessage({ type: 'chunk', buffer: copy.buffer }, [copy.buffer]);
          }
        };
      }

      let lastReport = 0;
      const result = await decodeXdelta(sourceFile, patchFile, sink, {
        cancelled: () => cancelled,
        progress(frac, outBytes) {
          const now = Date.now();
          if (now - lastReport > 250 || frac >= 1) {
            lastReport = now;
            self.postMessage({ type: 'progress', frac, outBytes });
          }
        }
      });
      if (syncHandle) { syncHandle.flush(); syncHandle.close(); syncHandle = null; }
      if (writable) { await writable.close(); writable = null; }
      self.postMessage({ type: 'done', mode, opfsName,
                         outBytes: result.outBytes, appHeader: result.appHeader });
    } catch (err) {
      try { if (syncHandle) syncHandle.close(); } catch (_) {}
      try { if (writable) await writable.abort(); } catch (_) {}
      self.postMessage({ type: 'error', message: String(err && err.message || err) });
    }
  };
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = { decodeXdelta, adler32, CODE_TABLE };
}
