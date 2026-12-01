"""NCAA 05 Mod Studio window (PyQt5)."""
import os
import sys
import traceback

from PyQt5.QtCore import Qt, QThread, pyqtSignal
from PyQt5.QtGui import QFont, QTextCursor, QTextDocument
from PyQt5.QtWidgets import (
    QApplication, QButtonGroup, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QMainWindow, QMessageBox, QPlainTextEdit, QPushButton, QRadioButton,
    QScrollArea, QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

from .. import __version__
from ..core.gcm import Disc
from ..core.text import RatingScale
from ..league import export_league_text, apply_league_text
from ..next_import import NextData, import_next, next_league_text
from ..roster import Roster, POSITIONS, YEARS
from ..sources import SaveRoster, TemplateRoster, LeagueFile, open_roster, open_league, write_file
from ..textroster import export_text, apply_text, _column, format_value, RATING_CODES

MONO = QFont('Consolas' if sys.platform == 'win32' else 'Monospace', 10)
MONO.setStyleHint(QFont.TypeWriter)


class Worker(QThread):
    done = pyqtSignal(object, object)   # result, error text
    note = pyqtSignal(str)

    def __init__(self, fn):
        super().__init__(); self.fn = fn

    def run(self):
        try:
            self.done.emit(self.fn(self.note.emit), None)
        except Exception:  # noqa: BLE001 - shown to the user
            self.done.emit(None, traceback.format_exc())


class TextPane(QWidget):
    """Plain-text editor with a find bar, NFL2K5Tool style."""
    lineDoubleClicked = pyqtSignal(int)

    def __init__(self):
        super().__init__()
        v = QVBoxLayout(self); v.setContentsMargins(0, 0, 0, 0)
        self.edit = QPlainTextEdit(); self.edit.setFont(MONO); self.edit.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.edit.mouseDoubleClickEvent = self._dbl
        row = QHBoxLayout()
        self.find = QLineEdit(); self.find.setPlaceholderText('Find (Enter for next)')
        self.find.returnPressed.connect(self.find_next)
        b = QPushButton('Find next'); b.clicked.connect(self.find_next)
        row.addWidget(self.find); row.addWidget(b)
        v.addLayout(row); v.addWidget(self.edit)

    def _dbl(self, ev):
        QPlainTextEdit.mouseDoubleClickEvent(self.edit, ev)
        self.lineDoubleClicked.emit(self.edit.textCursor().blockNumber())

    def find_next(self):
        t = self.find.text()
        if t and not self.edit.find(t):
            self.edit.moveCursor(QTextCursor.Start); self.edit.find(t)

    def text(self):
        return self.edit.toPlainText()

    def set_text(self, t):
        self.edit.setPlainText(t)

    def line(self, n):
        return self.edit.document().findBlockByNumber(n).text()

    def replace_line(self, n, text):
        block = self.edit.document().findBlockByNumber(n)
        c = QTextCursor(block); c.select(QTextCursor.LineUnderCursor); c.insertText(text)


class PlayerDialog(QDialog):
    """Form editor for one player line (opened by double-clicking the line)."""

    def __init__(self, parent, roster, cols, values):
        super().__init__(parent); self.setWindowTitle('Player')
        self.cols = cols; self.widgets = []
        form = QFormLayout()
        for (name, code), val in zip(cols, values):
            if code == 'PPOS':
                w = QComboBox(); w.addItems(POSITIONS); w.setCurrentText(val)
            elif code == 'PYER':
                w = QComboBox(); w.addItems(YEARS); w.setCurrentText(val)
            elif name in ('fname', 'lname') or code == 'PHGT' or code == 'PGID':
                w = QLineEdit(val)
                if code == 'PGID':
                    w.setReadOnly(True)
            else:
                w = QSpinBox()
                if code in RATING_CODES:
                    w.setRange(40, 99)
                elif code == 'PWGT':
                    w.setRange(160, 160 + roster.play.by_name['PWGT'].max)
                else:
                    f = roster.play.by_name.get(code)
                    lo = -(1 << (f.bits - 1)) if f is not None and f.type == 2 else 0
                    hi = ((1 << (f.bits - 1)) - 1) if f is not None and f.type == 2 else (f.max if f else 999)
                    w.setRange(lo, hi)
                try:
                    w.setValue(int(val))
                except ValueError:
                    pass
            form.addRow(name, w); self.widgets.append(w)
        inner = QWidget(); inner.setLayout(form)
        sc = QScrollArea(); sc.setWidget(inner); sc.setWidgetResizable(True)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept); bb.rejected.connect(self.reject)
        v = QVBoxLayout(self); v.addWidget(sc); v.addWidget(bb); self.resize(380, 640)

    def values(self):
        out = []
        for w in self.widgets:
            if isinstance(w, QComboBox):
                out.append(w.currentText())
            elif isinstance(w, QLineEdit):
                out.append(w.text())
            else:
                out.append(str(w.value()))
        return out


class Studio(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle('NCAA 05 Mod Studio %s' % __version__)
        self.disc = None; self.roster_src = None; self.roster = None; self.league = None
        self.roster_path = None; self.league_path = None; self.extra_files = {}
        self.workers = []
        tabs = QTabWidget(); self.setCentralWidget(tabs)
        tabs.addTab(self._roster_tab(), 'Rosters')
        tabs.addTab(self._league_tab(), 'Teams && Conferences')
        tabs.addTab(self._build_tab(), 'Disc && Build')
        self.statusBar().showMessage('Open a roster save (.gci), TEMPLATE.DAT, or your NCAA 05 disc image to begin.')
        self.resize(1200, 800)

    # helpers ------------------------------------------------------------------------------------------
    def info(self, title, text):
        QMessageBox.information(self, title, text)

    def error(self, title, text):
        QMessageBox.warning(self, title, text)

    def run_job(self, label, fn, on_done):
        self.statusBar().showMessage(label + '...')
        w = Worker(fn); self.workers.append(w)
        w.note.connect(lambda m: self.statusBar().showMessage(m))

        def finished(result, err):
            self.workers.remove(w)
            if err:
                self.statusBar().showMessage(label + ' failed.'); self.error(label, err.strip().splitlines()[-1] + '\n\n' + err)
            else:
                self.statusBar().showMessage(label + ' done.'); on_done(result)
        w.done.connect(finished); w.start()

    def _buttons(self, *pairs):
        row = QHBoxLayout()
        for text, fn in pairs:
            b = QPushButton(text); b.clicked.connect(fn); row.addWidget(b)
        row.addStretch(1)
        return row

    def make_roster(self):
        info = self.league.team_info() if self.league else None
        scale = RatingScale(self.league.rating_table()) if self.league else None
        self.roster = Roster(self.roster_src.db, info, scale)

    # rosters tab --------------------------------------------------------------------------------------
    def _roster_tab(self):
        w = QWidget(); v = QVBoxLayout(w)
        v.addLayout(self._buttons(('Open roster...', self.open_roster), ('Open from disc', self.roster_from_disc),
                                  ('Import NCAA NEXT rosters...', self.import_next),
                                  ('Apply', self.apply_roster), ('Save As...', self.save_roster),
                                  ('Auto depth charts', self.auto_depth), ('Check', self.check_roster),
                                  ('Reload text', self.refresh_roster)))
        self.roster_label = QLabel('No roster open.'); v.addWidget(self.roster_label)
        self.roster_text = TextPane(); self.roster_text.lineDoubleClicked.connect(self.edit_player)
        v.addWidget(self.roster_text)
        v.addWidget(QLabel('Tip: double-click a player line for a form. Lines in a Team block set the depth chart '
                           '(top = starter). Change the Key line to show fewer columns.'))
        return w

    def _set_roster_source(self, src, path):
        self.roster_src, self.roster_path = src, path
        self.make_roster(); self.refresh_roster()
        self.roster_label.setText('%s  -  %d players, %d teams' % (
            src.label, len(self.roster.play.records), len(self.roster.team_ids())))
        self.update_build_list()

    def open_roster(self):
        p, _ = QFileDialog.getOpenFileName(self, 'Open roster', '', 'Roster saves or TEMPLATE.DAT (*.gci *.gcs *.dat *.DAT);;All files (*)')
        if p:
            try:
                self._set_roster_source(open_roster(p), p)
            except Exception as e:  # noqa: BLE001
                self.error('Open roster', str(e))

    def roster_from_disc(self):
        if not self.require_disc():
            return
        self._set_roster_source(TemplateRoster(self.disc.read('TEMPLATE.DAT')), None)

    def refresh_roster(self):
        if self.roster:
            self.roster_text.set_text(export_text(self.roster))

    def apply_roster(self):
        if not self.roster:
            return self.error('Apply', 'Open a roster first.')
        rep = apply_text(self.roster, self.roster_text.text())
        if rep.errors:
            return self.error('Nothing applied', rep.summary() + '\n\n' + '\n'.join(rep.errors[:40]))
        self.refresh_roster(); self.statusBar().showMessage(rep.summary())

    def save_roster(self):
        if not self.roster_src:
            return
        if isinstance(self.roster_src, TemplateRoster):
            p, _ = QFileDialog.getSaveFileName(self, 'Save TEMPLATE.DAT', 'TEMPLATE.DAT', 'TEMPLATE.DAT (*.DAT)')
        else:
            p, _ = QFileDialog.getSaveFileName(self, 'Save roster', self.roster_path or 'roster.gci', 'Roster save (*.gci *.gcs)')
        if p:
            try:
                write_file(p, self.roster_src.to_bytes()); self.statusBar().showMessage('Saved ' + p)
            except Exception as e:  # noqa: BLE001
                self.error('Save', str(e))

    def import_next(self):
        if not self.roster:
            return self.error('Import', 'Open the NCAA 05 roster to import into first (a .gci save or TEMPLATE.DAT).')
        p, _ = QFileDialog.getOpenFileName(self, 'NCAA NEXT TEMPLATE.DAT (from the NEXT ISO installer: mod/DATA)', '', 'TEMPLATE.DAT (*.DAT);;All files (*)')
        if not p:
            return
        roster = self.roster

        def job(note):
            nd = NextData(open(p, 'rb').read())
            return import_next(roster, nd, log=note)

        def done(rep):
            self.refresh_roster()
            cut = [r for r in rep if 'cut' in r[4]]
            fixed = sum(int(part.split()[0]) for r in rep for part in r[4].split('; ') if 'weights repaired' in part)
            self.info('NCAA NEXT import', '%d teams imported.%s%s\nReview the text (Check lists anything odd), then Save As.' % (
                sum(1 for r in rep if r[4].startswith('imported')),
                ('\n%d teams were trimmed to fit NCAA 05 (70-man ID limit / 8,190-player table).' % len(cut)) if cut else '',
                ('\n%d weights that did not fit the position were replaced with a height-based estimate.' % fixed) if fixed else ''))
        self.run_job('Importing NEXT rosters', job, done)

    def auto_depth(self):
        if not self.roster:
            return
        for tg in self.roster.team_ids():
            self.roster.auto_depth(tg, keep_special=False); self.roster.fix_captains(tg)
        self.refresh_roster(); self.statusBar().showMessage('Depth charts rebuilt from each team\'s order.')

    def check_roster(self):
        if self.roster:
            issues = self.roster.check()
            self.info('Check', '\n'.join(issues[:80]) + ('\n...' if len(issues) > 80 else '') if issues else 'No problems found.')

    def edit_player(self, n):
        if not self.roster:
            return
        line = self.roster_text.line(n)
        if not line or line.startswith(('#', 'Key=', 'Team')) or '=' in line:
            return
        key = None
        for k in range(n, -1, -1):
            t = self.roster_text.line(k)
            if t.startswith('Key='):
                key = t[4:]; break
        try:
            cols = [_column(self.roster, c.strip()) for c in key.split(',')]
        except Exception:  # noqa: BLE001
            return
        vals = line.split(',')
        if len(vals) != len(cols):
            return self.error('Player', 'This line has %d values but the Key has %d columns.' % (len(vals), len(cols)))
        d = PlayerDialog(self, self.roster, cols, vals)
        if d.exec_() == QDialog.Accepted:
            self.roster_text.replace_line(n, ','.join(d.values()))
            self.statusBar().showMessage('Line updated; press Apply to write it into the roster.')

    # league tab ---------------------------------------------------------------------------------------
    def _league_tab(self):
        w = QWidget(); v = QVBoxLayout(w)
        v.addLayout(self._buttons(('Open LEAGUE.DAT...', self.open_league), ('Open from disc', self.league_from_disc),
                                  ('Import NCAA NEXT names && conferences...', self.import_next_league),
                                  ('Apply', self.apply_league), ('Save As...', self.save_league),
                                  ('Show all teams', lambda: self.refresh_league(True))))
        self.league_label = QLabel('No LEAGUE.DAT open.'); v.addWidget(self.league_label)
        self.league_text = TextPane(); v.addWidget(self.league_text)
        return w

    def _set_league(self, lf, path):
        self.league, self.league_path = lf, path
        self.refresh_league()
        self.league_label.setText('%s  -  %d teams, %d conferences' % (lf.label, len(lf.db['TEAM']), len(lf.db['CONF'])))
        if self.roster_src:
            self.make_roster(); self.refresh_roster()
        self.update_build_list()

    def open_league(self):
        p, _ = QFileDialog.getOpenFileName(self, 'Open LEAGUE.DAT', '', 'LEAGUE.DAT (*.DAT);;All files (*)')
        if p:
            try:
                self._set_league(open_league(p), p)
            except Exception as e:  # noqa: BLE001
                self.error('Open LEAGUE.DAT', str(e))

    def league_from_disc(self):
        if self.require_disc():
            self._set_league(LeagueFile(self.disc.read('LEAGUE.DAT')), None)

    def refresh_league(self, include_all=False):
        if self.league:
            self.league_text.set_text(export_league_text(self.league, include_all))

    def apply_league(self):
        if not self.league:
            return self.error('Apply', 'Open LEAGUE.DAT first.')
        errors, n = apply_league_text(self.league, self.league_text.text())
        if errors:
            return self.error('Nothing applied', '\n'.join(errors[:40]))
        self.refresh_league()
        if self.roster_src:
            self.make_roster(); self.refresh_roster()
        self.statusBar().showMessage('%d change(s) applied.' % n)

    def import_next_league(self):
        if not self.league:
            return self.error('Import', 'Open NCAA 05\'s LEAGUE.DAT first.')
        p, _ = QFileDialog.getOpenFileName(self, 'NCAA NEXT LEAGUE.DAT (from the NEXT ISO installer: mod/DATA)', '', 'LEAGUE.DAT (*.DAT);;All files (*)')
        if p:
            try:
                self.league_text.set_text(next_league_text(open(p, 'rb').read(), self.league))
                self.statusBar().showMessage('NEXT names and conferences loaded as text. Review, then Apply.')
            except Exception as e:  # noqa: BLE001
                self.error('Import', str(e))

    def save_league(self):
        if self.league:
            p, _ = QFileDialog.getSaveFileName(self, 'Save LEAGUE.DAT', 'LEAGUE.DAT', 'LEAGUE.DAT (*.DAT)')
            if p:
                write_file(p, self.league.to_bytes()); self.statusBar().showMessage('Saved ' + p)

    # build tab ----------------------------------------------------------------------------------------
    def _build_tab(self):
        w = QWidget(); v = QVBoxLayout(w)
        v.addLayout(self._buttons(('Open NCAA 05 disc image...', self.open_disc), ('Add replacement file...', self.add_file),
                                  ('Remove selected', self.remove_file)))
        v.addLayout(self._buttons(('Port NEXT uniforms (helmets, numbers, facemasks)...', self.port_uniforms)))
        self.disc_label = QLabel('No disc image open.'); v.addWidget(self.disc_label)
        v.addWidget(QLabel('Files that will be replaced on the disc:'))
        self.build_list = QListWidget(); v.addWidget(self.build_list)
        self.mode_iso = QRadioButton('New disc image (.iso) - files that grow are appended; the original is not changed')
        self.mode_dir = QRadioButton('Dolphin folder (sys/ + files/) - open sys/main.dol in Dolphin')
        self.mode_iso.setChecked(True); g = QButtonGroup(w); g.addButton(self.mode_iso); g.addButton(self.mode_dir)
        v.addWidget(self.mode_iso); v.addWidget(self.mode_dir)
        v.addLayout(self._buttons(('Build...', self.build)))
        self.build_log = QPlainTextEdit(); self.build_log.setReadOnly(True); self.build_log.setFont(MONO)
        v.addWidget(self.build_log)
        return w

    def require_disc(self):
        if self.disc is None:
            self.open_disc()
        return self.disc is not None

    def open_disc(self):
        p, _ = QFileDialog.getOpenFileName(self, 'NCAA Football 2005 disc image', '', 'Disc images (*.iso *.gcm);;All files (*)')
        if not p:
            return
        try:
            d = Disc(p)
        except Exception as e:  # noqa: BLE001
            return self.error('Open disc', str(e))
        if not d.game_id.startswith('GCU'):
            self.error('Open disc', 'This image is %s (%s), not NCAA Football 2005 (GCUE69).' % (d.game_id, d.title))
        self.disc = d
        self.disc_label.setText('%s  %s  -  %d files%s' % (d.game_id, d.title, len(d.files),
                                '   (NKit image: reading works; for building, a full ISO is the safer input)' if d.nkit else ''))
        self.update_build_list()

    def staged(self):
        out = {}
        if isinstance(self.roster_src, TemplateRoster):
            out['TEMPLATE.DAT'] = ('roster tab', None)
        if self.league is not None:
            out['LEAGUE.DAT'] = ('teams tab', None)
        for name, path in self.extra_files.items():
            out[name] = (path, path)
        return out

    def update_build_list(self):
        self.build_list.clear()
        for name, (src, _) in sorted(self.staged().items()):
            self.build_list.addItem('%s   <-   %s' % (name, src))
        if isinstance(self.roster_src, SaveRoster):
            self.build_list.addItem('(the roster tab holds a memory-card save; use Save As for it - it is not part of the disc)')

    def add_file(self):
        if not self.require_disc():
            return
        p, _ = QFileDialog.getOpenFileName(self, 'Replacement file (named like the disc file it replaces)')
        if p:
            try:
                name = self.disc.find(os.path.basename(p)).path
            except Exception as e:  # noqa: BLE001
                return self.error('Add file', '%s\nName the file exactly like the disc file it replaces.' % e)
            self.extra_files[name] = p; self.update_build_list()

    def port_uniforms(self):
        if not self.require_disc():
            return
        src = QFileDialog.getExistingDirectory(self, 'NCAA NEXT textures folder (PCSX2 textures/SLUS-21214, or the NEXT download)')
        if not src:
            return
        out, _ = QFileDialog.getSaveFileName(self, 'Save the new PLADATA.DAT', 'PLADATA.DAT', 'PLADATA.DAT (*.DAT)')
        if not out:
            return
        disc, league = self.disc, self.league
        from ..uniform_port import port_from_disc

        def job(note):
            return port_from_disc(disc, src, out, league, None, log=note)

        def done(rep):
            name = disc.find('PLADATA.DAT').path
            self.extra_files[name] = out; self.update_build_list()
            msg = '%d team(s), %d uniform(s), %d texture(s) replaced. PLADATA.DAT is staged for the build.' % (
                rep['teams'], rep['bundles'], rep['textures'])
            if rep['skipped']:
                msg += '\nNo NEXT art matched TGID(s): ' + ', '.join(map(str, rep['skipped']))
            self.build_log.appendPlainText(msg)
        self.run_job('Porting uniforms', job, done)

    def remove_file(self):
        item = self.build_list.currentItem()
        if item:
            self.extra_files.pop(item.text().split('   <-')[0], None); self.update_build_list()

    def build(self):
        if not self.require_disc():
            return
        staged = self.staged()
        if not staged:
            return self.error('Build', 'Nothing to build yet: open TEMPLATE.DAT/LEAGUE.DAT from the disc, edit, Apply.')
        folder = self.mode_dir.isChecked()
        if folder:
            out = QFileDialog.getExistingDirectory(self, 'Empty folder for the Dolphin build')
        else:
            out, _ = QFileDialog.getSaveFileName(self, 'Modded disc image', 'NCAA05-mod.iso', 'Disc image (*.iso)')
        if not out:
            return
        try:
            data = {}
            for name, (_, path) in staged.items():
                if name == 'TEMPLATE.DAT' and path is None:
                    data[name] = self.roster_src.to_bytes()
                elif name == 'LEAGUE.DAT' and path is None:
                    data[name] = self.league.to_bytes()
                else:
                    data[name] = open(path, 'rb').read()
        except Exception as e:  # noqa: BLE001
            return self.error('Build', str(e))
        disc = self.disc

        def job(note):
            if folder:
                disc.extract(out, data, progress=lambda p: note('Writing ' + p))
                return {n: 'written' for n in data}
            return disc.build_image(out, data, progress=lambda p: note('Wrote ' + p))

        def done(res):
            lines = ['%s: %s' % kv for kv in res.items()]
            lines.append('Done: ' + (out + '/sys/main.dol  (open this in Dolphin)' if folder else out))
            self.build_log.appendPlainText('\n'.join(lines))
        self.run_job('Building', job, done)


def run():
    app = QApplication.instance() or QApplication(sys.argv)
    w = Studio(); w.show()
    return app.exec_()


if __name__ == '__main__':
    sys.exit(run())
