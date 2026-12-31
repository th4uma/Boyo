"""Hierarchy and write failures must stay visible without changing review state."""
import os
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
import unittest
from unittest.mock import Mock

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from boyo.group_navigation import GroupNavigation, META
from boyo.settings_io import SettingsWriter
from boyo.gui import MainWindow


class RedesignTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_subgroups_stay_inside_an_expanded_parent_and_progress_updates_in_place(self):
        tree = GroupNavigation()
        assets = {aid: {'decision': 'pending'} for aid in range(1, 16)}
        groups = [dict(id='a', split_parent='original', split_number=1, review_number=1,
                       keep=1, members=list(range(1, 11)), candidates=[]),
                  dict(id='b', split_parent='original', split_number=2, review_number=1,
                       keep=11, members=list(range(11, 16)), candidates=[])]
        tree.set_groups(groups, assets); tree.setCurrentRow(1); tree.resize(260, 350); tree.show()
        self.app.processEvents()
        parent = tree.topLevelItem(0)
        self.assertEqual(tree.topLevelItemCount(), 1)
        self.assertEqual(parent.childCount(), 2)
        self.assertIs(tree.item(1).parent(), parent)
        QTest.mouseDClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=tree.visualItemRect(parent).center())
        self.assertTrue(parent.isExpanded())
        tree.setCurrentRow(1)
        assets[11]['decision'] = 'keep'; tree.update_rows([1], assets)
        self.assertEqual(tree.currentRow(), 1)
        self.assertIs(tree.topLevelItem(0), parent)
        self.assertEqual(parent.data(0, META)['done'], 1)
        self.assertEqual(tree.item(0).data(0, META)['done'], 0)
        self.assertEqual(tree.item(1).data(0, META)['done'], 1)
        tree.close(); tree.deleteLater(); self.app.processEvents()

    def test_failed_settings_remain_available_and_retry_saves_the_latest_snapshot(self):
        runtime = Mock(); runtime.save_settings.side_effect = PermissionError('locked')
        writer = SettingsWriter(runtime); results = []; writer.finished.connect(results.append)
        with self.assertLogs(level='ERROR'):
            writer.save({'album': 'old'}); writer.pool.submit(lambda: None).result(timeout=3)
        self.app.processEvents()
        self.assertEqual(writer.unsaved, {'album': 'old'})
        self.assertEqual(results, ['locked'])
        runtime.save_settings.side_effect = None
        writer.save({'album': 'current'}); writer.pool.submit(lambda: None).result(timeout=3)
        self.app.processEvents()
        self.assertIsNone(writer.unsaved)
        self.assertEqual(runtime.save_settings.call_args.args[0], {'album': 'current'})
        with self.assertLogs(level='ERROR'):
            runtime.save_settings.side_effect = PermissionError('locked')
            writer.save({'album': 'retry'}); writer.pool.submit(lambda: None).result(timeout=3)
        runtime.save_settings.side_effect = None; writer.retry()
        writer.pool.submit(lambda: None).result(timeout=3); self.app.processEvents()
        self.assertIsNone(writer.unsaved)
        self.assertEqual(runtime.save_settings.call_args.args[0], {'album': 'retry'})
        writer.pool.shutdown(wait=True)

    def test_unknown_photo_state_is_not_displayed_as_pending(self):
        with self.assertRaises(KeyError):
            MainWindow.photo_bucket({'protected': False}, 'broken')

    def test_reclassification_link_belongs_to_the_parent_header(self):
        tree=GroupNavigation();assets={aid:{'decision':'pending'} for aid in range(15)}
        tree.set_groups([dict(id='large',review_number=1,keep=0,members=list(assets),candidates=[])],assets)
        selected=[];tree.splitRequested.connect(selected.append);tree.resize(260,250);tree.show();self.app.processEvents()
        rect=tree.visualItemRect(tree.topLevelItem(0))
        point=rect.topRight();point.setX(point.x()-45);point.setY(rect.y()+47)
        QTest.mouseClick(tree.viewport(),Qt.MouseButton.LeftButton,pos=point)
        self.assertEqual(selected,[0])
        tree.close();tree.deleteLater();self.app.processEvents()


if __name__ == '__main__': unittest.main()
