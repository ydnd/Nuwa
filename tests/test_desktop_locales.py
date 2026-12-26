"""Verify the text resources exported with the Windows application."""
from pathlib import Path
import csv
import re
from unittest import TestCase
from xml.etree import ElementTree

DESKTOP = Path(__file__).resolve().parents[1] / 'desktop'


class DesktopLanguages(TestCase):
    def setUp(self):
        with (DESKTOP/'strings.tsv').open(encoding='utf-8-sig', newline='') as stream:
            rows = list(csv.reader(stream, delimiter='\t', quoting=csv.QUOTE_NONE))
        self.terms = {row[0]: row for row in rows}
        self.assertEqual(len(rows), len(self.terms))

    def test_five_complete_languages_and_placeholders(self):
        for key, row in self.terms.items():
            self.assertEqual(len(row), 5, key)
            args = sorted(re.findall(r'\{\d+\}', key))
            for text in row:
                self.assertTrue(text.strip(), key)
                self.assertEqual(sorted(re.findall(r'\{\d+\}', text)), args, key)

    def test_window_strings(self):
        self.assertEqual(ElementTree.parse(DESKTOP/'Main.xaml').getroot().get('Title'), '女娲')
        for window in ('Main.xaml', 'Review.xaml'):
            for element in ElementTree.parse(DESKTOP/window).iter():
                for value in [element.text, *element.attrib.values()]:
                    if value and value.strip() != '女娲' and re.search(r'[\u4e00-\u9fff]', value):
                        self.assertIn(value.strip(), self.terms, window)

    def test_dynamic_ui_strings(self):
        for name in ('Main.cs', 'Review.cs', 'Project.cs', 'Locale.cs'):
            text = (DESKTOP/name).read_text(encoding='utf-8-sig')
            for key in re.findall(r'\bL\.(?:T|F)\("([^"]+)"', text):
                self.assertIn(key, self.terms, name)
        for name in ('build.ps1','run.ps1'):
            build = (DESKTOP/name).read_text(encoding='utf-8-sig')
            self.assertIn('strings.tsv', build)
            self.assertIn('Locale', build)
