import unittest

from app.services.transliteration import has_indic_script, romanize, tokens_match


class RomanizeTests(unittest.TestCase):
    def test_hindi_is_written_in_everyday_latin_letters(self) -> None:
        self.assertEqual(romanize("मैं कमल हूँ"), "main kamal hoon")
        self.assertEqual(romanize("आर्टिकॉग के साथ"), "aartikog ke saath")
        self.assertEqual(romanize("ज़िंदगी फ़िल्म"), "zindagee film")

    def test_telugu_keeps_its_spoken_final_vowel(self) -> None:
        self.assertEqual(romanize("కమలం"), "kamalam")
        self.assertEqual(romanize("నమస్కారం"), "namaskaaram")

    def test_english_and_mixed_text_is_kept(self) -> None:
        self.assertEqual(romanize("Admission open now"), "Admission open now")
        self.assertEqual(romanize("Parul में admission"), "Parul men admission")
        self.assertFalse(has_indic_script("plain text"))
        self.assertTrue(has_indic_script("पारुल"))


class BrandMatchTests(unittest.TestCase):
    def test_brand_names_match_across_scripts(self) -> None:
        self.assertTrue(tokens_match("पारुल यूनिवर्सिटी में", ["Parul University"]))
        self.assertTrue(tokens_match("आर्टिकॉग के साथ", ["Articog"]))
        self.assertTrue(tokens_match("నమస్కారం పారుల్ యూనివర్సిటీ", ["Parul"]))
        self.assertTrue(tokens_match("एडमिशन", ["Admission"]))
        self.assertTrue(tokens_match("Visit PARUL today", ["Parul"]))

    def test_similar_but_different_words_do_not_match(self) -> None:
        self.assertFalse(tokens_match("मोती पर्ल", ["Parul"]))
        self.assertFalse(tokens_match("We sell pearls", ["Parul"]))
        self.assertFalse(tokens_match("artistic work", ["Articog"]))
        self.assertFalse(tokens_match("universal remote", ["University"]))
        self.assertFalse(tokens_match("", ["Parul"]))
        self.assertFalse(tokens_match("Parul", []))


if __name__ == "__main__":
    unittest.main()
