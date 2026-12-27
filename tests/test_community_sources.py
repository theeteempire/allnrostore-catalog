import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from community_sources import parse_index, refresh, SOURCES, repo_id

class SourcesTest(unittest.TestCase):
    def test_tsv_only_nro_and_canonical(self):
        text = "IZSTORE4\napp\ta\tnro\nrepository\thttps://github.com/Test/Tool\napp\tb\tiza\nrepository\thttps://github.com/Test/Other\napp\tc\tnro\nrepository\thttps://github.com.evil/Test/X\n"
        self.assertEqual(parse_index(text, 'tsv'), {'test/tool'})
        self.assertIsNone(repo_id('https://github.com/Test/Tool/releases/latest'))

    def test_markdown(self):
        text = "| App | [Yes](https://github.com/Test/Tool/) | GitHub | Tools | Author | Application |\n| Plug | [Yes](https://github.com/Test/Plugin) | GitHub | Tools | Author | Plugin |"
        self.assertEqual(parse_index(text, 'markdown'), {'test/tool'})

    def test_outage_and_daily_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / 'snapshot.json'
            def fetch(url):
                return ("| App | [Yes](https://github.com/Test/Tool/) | GitHub | Tools | Author | Application |" if url.endswith('.md') else
                        "IZSTORE4\napp\ta\tnro\nrepository\thttps://github.com/Test/Tool\n")
            first = refresh(state, fetch, '2026-12-26')
            self.assertEqual(len(first), len(SOURCES))
            def failed(url):
                raise OSError("offline")
            self.assertEqual(refresh(state, failed, '2026-12-26'), first)
            self.assertEqual(refresh(state, failed, '2026-12-27'), first)
            self.assertEqual(refresh(state, lambda _: 'garbage', '2026-12-27'), first)

if __name__ == '__main__':
    unittest.main()
