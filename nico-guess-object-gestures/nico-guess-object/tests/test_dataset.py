import csv
from pathlib import Path
import tempfile
import unittest
from nico_game.dataset import FIELDS, read_manifest


class DatasetTests(unittest.TestCase):
    def validate(self, rows):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "manifest.csv"
            with path.open("w", newline="", encoding="utf-8") as file:
                writer = csv.DictWriter(file, fieldnames=FIELDS)
                writer.writeheader()
                writer.writerows(rows)
            return read_manifest(path, {"mug", "other"}, require_images=False)

    def row(self, file, instance="mug1", session="s1", split="train"):
        return dict(zip(FIELDS, [file, "mug", instance, session, "cam1", split]))

    def test_valid_groups(self):
        self.assertEqual(len(self.validate([self.row("a.jpg"), self.row("b.jpg", "mug2", "s2", "test")])), 2)

    def test_session_and_instance_leakage_rejected(self):
        for instance, session in [("mug2", "s1"), ("mug1", "s2")]:
            with self.assertRaises(ValueError):
                self.validate([self.row("a.jpg"), self.row("b.jpg", instance, session, "test")])

    def test_duplicate_and_outside_paths_rejected(self):
        for second in ["a.jpg", "../a.jpg"]:
            with self.assertRaises(ValueError):
                self.validate([self.row("a.jpg"), self.row(second)])

    def test_empty_dataset_rejected(self):
        with self.assertRaises(ValueError):
            self.validate([])

    def test_identical_content_across_splits_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "a.jpg").write_bytes(b"same image content")
            (root / "b.jpg").write_bytes(b"same image content")
            manifest = root / "manifest.csv"
            with manifest.open("w", newline="", encoding="utf-8") as file:
                writer = csv.DictWriter(file, fieldnames=FIELDS)
                writer.writeheader()
                writer.writerows([self.row("a.jpg"), self.row("b.jpg", "mug2", "s2", "test")])
            with self.assertRaisesRegex(ValueError, "Identical image content"):
                read_manifest(manifest, {"mug", "other"})
