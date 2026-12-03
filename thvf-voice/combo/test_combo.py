import unittest
import numpy as np
from generate import norm, cer, group_texts, map_line_intervals, tail_metrics, choose_sequence, GROUPS

class ComboTests(unittest.TestCase):
    def test_normalization_and_cer(self):
        self.assertEqual(norm("ＡＢＣ，巴菲特！"), "ABC巴菲特")
        self.assertEqual(cer("巴菲特", "巴菲特。"), 0.0)
        self.assertAlmostEqual(cer("巴菲特", "巴菲"), 1 / 3)

    def test_grouping_is_two_or_three_sentences(self):
        lines = [f"第{i}句。" for i in range(14)]
        groups = group_texts(lines)
        self.assertEqual([b-a for a,b in GROUPS], [3, 3, 3, 3, 2])
        self.assertEqual(len(groups), 5)
        self.assertEqual("".join(groups), "".join(lines))

    def test_alignment_line_mapping(self):
        lines = ["今天。", "巴菲特去世。"]
        words = [
            {"text":"今","start":0.0,"end":0.1},{"text":"天","start":0.1,"end":0.2},
            {"text":"巴","start":0.3,"end":0.4},{"text":"菲","start":0.4,"end":0.5},
            {"text":"特","start":0.5,"end":0.6},{"text":"去","start":0.6,"end":0.7},
            {"text":"世","start":0.7,"end":0.8},
        ]
        self.assertEqual(map_line_intervals(lines, words), [(0.0,0.2),(0.3,0.8)])

    def test_tail_detection(self):
        sr = 24000
        t = np.arange(sr // 2) / sr
        tone = (np.sin(2*np.pi*180*t) * 5000).astype(np.int16)
        clean = np.concatenate([tone, np.zeros(sr//5, dtype=np.int16)])
        self.assertFalse(tail_metrics(clean)["tail_cut_suspect"])
        self.assertTrue(tail_metrics(tone)["tail_cut_suspect"])

    def test_sequence_selection(self):
        groups = [
            [{"id":"a1","score":0.1,"pitch_median_hz":150.0},{"id":"a2","score":0.3,"pitch_median_hz":155.0}],
            [{"id":"b1","score":0.2,"pitch_median_hz":160.0},{"id":"b2","score":0.1,"pitch_median_hz":250.0}],
            [{"id":"c1","score":0.1,"pitch_median_hz":170.0}],
        ]
        refs = [{"median_hz":150.0},{"median_hz":160.0},{"median_hz":170.0}]
        selected = choose_sequence(groups, refs)
        self.assertEqual([x["id"] for x in selected], ["a1","b1","c1"])

if __name__ == "__main__":
    unittest.main()
