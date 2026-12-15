"""Search metadata contracts for the published site and redirects."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import hooks


class SearchTests(unittest.TestCase):
    def test_sitemap_matches_published_pages_only(self):
        base = "https://example.org/project/"
        with tempfile.TemporaryDirectory() as directory:
            site = Path(directory)
            page = site / "index.html"
            page.write_text(f'<link rel="canonical" href="{base}">')
            pages = [SimpleNamespace(abs_dest_path=page, url="./")]
            for urls in ([base], [], [base, base], [base, base + "old/"], ["/project/"]):
                entries = "".join(f"<url><loc>{url}</loc></url>" for url in urls)
                (site / "sitemap.xml").write_text(
                    f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{entries}</urlset>'
                )
                if urls == [base]:
                    hooks.check_sitemap(site, base, pages)
                    self.assertIn(f"Sitemap: {base}sitemap.xml", (site / "robots.txt").read_text())
                else:
                    with self.assertRaises(ValueError):
                        hooks.check_sitemap(site, base, pages)

    def test_only_redirects_may_opt_out_of_indexing(self):
        target = "https://example.org/new/"
        with tempfile.TemporaryDirectory() as directory:
            page = Path(directory) / "old.html"
            page.write_text(hooks.REDIRECT_PAGE.format(canonical=target, target=target, title="New"))
            hooks.check_page(page, target, redirect=True)
            with self.assertRaises(ValueError):
                hooks.check_page(page, target)
            with self.assertRaises(ValueError):
                hooks.check_page(page, target + "wrong/", redirect=True)
