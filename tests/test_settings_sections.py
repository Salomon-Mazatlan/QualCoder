"""Settings dialog: sidebar sections, pages of cards and the AI section requested by callers."""

import os
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch

from PyQt6 import QtGui, QtWidgets, sip

from qualcoder.app import App
from qualcoder.settings import AI_SECTION, SECTION_ICONS, DialogSettings


class TestSettingsSections(TestCase):

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        cls.qt_app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        translation = patch('builtins._', side_effect=lambda text: text, create=True)
        translation.start()
        self.addCleanup(translation.stop)
        icons = patch('qualcoder.settings.qta.icon', return_value=QtGui.QIcon())
        icons.start()
        self.addCleanup(icons.stop)
        self.application = App.__new__(App)
        self.application.confighome = temporary_directory.name
        self.application.configpath = str(Path(temporary_directory.name) / 'config.ini')
        self.application.conn = None
        self.application.ai_models = []
        self.application.settings = self.application.default_settings
        self.application.settings.update({'language': 'en', 'report_text_context_style': 'Bold',
                                          'report_text_context_characters': 100})
        self.application.settings, _ = self.application.check_and_add_additional_settings(
            self.application.settings, [])

    def _dialog(self, **arguments):
        dialog = DialogSettings(self.application, **arguments)
        self.addCleanup(sip.delete, dialog)
        return dialog

    def test_every_section_of_the_sidebar_has_its_page(self):
        dialog = self._dialog()
        sections = dialog.ui.listWidget_sections
        self.assertEqual(sections.count(), dialog.ui.stackedWidget.count())
        self.assertEqual(sections.count(), len(SECTION_ICONS))
        self.assertEqual(sections.currentRow(), 0)
        for row in range(sections.count()):
            sections.setCurrentRow(row)
            self.assertEqual(dialog.ui.stackedWidget.currentIndex(), row)

    def test_ai_section_is_the_page_with_the_ai_controls(self):
        dialog = self._dialog()
        ai_page = dialog.ui.stackedWidget.widget(AI_SECTION)
        self.assertTrue(ai_page.isAncestorOf(dialog.ui.checkBox_AI_enable))
        self.assertTrue(ai_page.isAncestorOf(dialog.ui.widget_AI_advanced_options))

    def test_requested_ai_section_opens_on_the_ai_page(self):
        for section in ('AI', 'advanced AI'):
            with self.subTest(section=section):
                dialog = self._dialog(section=section)
                self.assertEqual(dialog.ui.listWidget_sections.currentRow(), AI_SECTION)
                self.assertEqual(dialog.ui.stackedWidget.currentIndex(), AI_SECTION)

    def test_new_profile_button_follows_the_ai_switch(self):
        dialog = self._dialog()
        with patch('qualcoder.settings.ai_runtime_ready', return_value=True):
            dialog.ui.checkBox_AI_enable.setChecked(True)
            self.assertTrue(dialog.ui.pushButton_ai_new_profile.isEnabled())
            dialog.ui.checkBox_AI_enable.setChecked(False)
            self.assertFalse(dialog.ui.pushButton_ai_new_profile.isEnabled())
