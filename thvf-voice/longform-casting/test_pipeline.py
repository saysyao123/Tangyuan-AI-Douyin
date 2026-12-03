import json,unittest
from pathlib import Path
from generate import GROUPS,choose_sequence,norm
ROOT=Path(__file__).resolve().parents[1]
class LongformCastingTests(unittest.TestCase):
 def setUp(self):
  self.script=json.loads((ROOT/"longform/script.json").read_text(encoding="utf-8"))
  self.profiles=json.loads((ROOT/"longform-casting/profiles.json").read_text(encoding="utf-8"))
  self.keys=json.loads((ROOT/"longform-casting/kazi_keywords.json").read_text(encoding="utf-8"))
 def test_exact_ten_user_selected_ids(self):
  self.assertEqual(set(self.profiles),{"S02","S04","S09","S13","S12","S15","S18","S20","S23","S24"})
 def test_locked_source(self):
  self.assertEqual(len(self.script["segments"]),11)
  self.assertEqual(len("".join(self.script["segments"])),783)
 def test_grouping_preserves_source(self):
  lines=self.script["segments"];groups=["".join(lines[a:b]) for a,b in GROUPS]
  self.assertEqual("".join(groups),"".join(lines))
  self.assertEqual([b-a for a,b in GROUPS],[2,2,2,2,3])
 def test_kazi_keywords_match_all_phrases(self):
  import re
  phrases=[p for line in self.script["segments"] for p in re.findall(r"[^，。？！；：]+[，。？！；：]?",line)]
  self.assertEqual(len(phrases),76);self.assertEqual(len(self.keys),76)
  for p,k in zip(phrases,self.keys):
   self.assertIn(k,p)
   self.assertLessEqual(len(norm(p)),22)
 def test_sequence_selector_keeps_best_stable_path(self):
  groups=[
   [{"id":"a1","score":.1,"pitch_median_hz":150},{"id":"a2","score":.3,"pitch_median_hz":250}],
   [{"id":"b1","score":.1,"pitch_median_hz":160},{"id":"b2","score":.05,"pitch_median_hz":250}],
   [{"id":"c1","score":.1,"pitch_median_hz":170}]
  ]
  refs=[{"median_hz":150},{"median_hz":160},{"median_hz":170}]
  self.assertEqual([x["id"] for x in choose_sequence(groups,refs)],["a1","b1","c1"])
if __name__=="__main__":unittest.main()
