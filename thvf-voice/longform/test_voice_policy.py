import json,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
class VoicePolicyTest(unittest.TestCase):
 def test_primary(self):
  p=json.loads((ROOT/"thvf-voice/config/voice-policy.json").read_text(encoding="utf-8"))
  self.assertEqual(p["status"],"USER_APPROVED_DEFAULT_PENDING_TIMELINE_INTEGRATION")
  self.assertEqual(p["primary"]["model"],"Qwen3-TTS 0.6B CustomVoice")
  self.assertEqual(p["primary"]["speaker"],"dylan")
  self.assertEqual(p["primary"]["quantization"],"Q4_K_M")
  self.assertEqual(p["primary"]["delivery_rate"],1.35)
  self.assertIn("sha256:",p["primary"]["container_image"])
  self.assertIn("not production forced alignment",p["production_gates"]["alignment_warning"])
 def test_fallback_and_legacy_are_separate(self):
  f=json.loads((ROOT/"thvf-voice/config/edge-fallback-135.json").read_text(encoding="utf-8"))
  old=json.loads((ROOT/"thvf-voice/config/voice.json").read_text(encoding="utf-8"))
  self.assertEqual(f,{"voice":"zh-CN-YunxiNeural","rate":"+35%","boundary":"WordBoundary"})
  self.assertEqual(old["voice"],"zh-CN-YunxiNeural")
  self.assertEqual(old["rate"],"+50%")
 def test_longform_docs_do_not_claim_alignment(self):
  s=(ROOT/"thvf-voice/longform/README.md").read_text(encoding="utf-8")
  self.assertIn("not forced alignment",s)
  self.assertIn("Yunxi +35%",s)
if __name__=="__main__":unittest.main()
