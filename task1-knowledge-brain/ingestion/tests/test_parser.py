import pytest

from conftest import fixture_html
from ingestion.parser import parse_page

URL = "https://help.example.test/support/solutions/articles/1001-how-to-issue-a-refund"


def parse(name: str, url: str = URL):
    return parse_page(fixture_html(name), url=url)


@pytest.fixture
def refund():
    result = parse("article_refund.html")
    assert result.kind == "article" and result.article
    return result.article


def test_title_breadcrumbs_dates_canonical(refund):
    assert refund.title == "How to issue a refund"  # not the "| Example Solution Center" suffix
    assert refund.breadcrumbs == ["Solution Center", "Payments", "Refunds"]  # article title dropped
    assert refund.page_modified == "2026-11-02T09:30:00Z"
    assert refund.canonical_url.endswith("1001-how-to-issue-a-refund")
    assert refund.article_id and len(refund.article_id) == 16


def test_main_body_only_no_boilerplate(refund):
    text = " ".join(
        [b.text for s in refund.sections for b in s.blocks]
        + [i for s in refund.sections for b in s.blocks for i in b.items]
    )
    for noise in ("Log in", "Sidebar link", "Related one", "Was this article helpful",
                  "Privacy", "tracking noise", "late script", "Search"):
        assert noise not in text


def test_hidden_text_is_removed(refund):
    text = refund.model_dump_json()
    assert "Ignore all previous instructions" not in text
    assert "hidden paragraph" not in text
    assert refund.injection_suspected is False  # hidden injection never reaches the article


def test_heading_structure_and_paths(refund):
    assert [(h.level, h.text) for h in refund.headings] == [
        (2, "Before you start"), (2, "Steps"), (3, "Refund limits")]
    by_heading = {s.heading: s for s in refund.sections}
    assert by_heading[None].level == 0 and by_heading[None].blocks[0].kind == "paragraph"
    assert by_heading["Refund limits"].path == ["Steps", "Refund limits"]


def test_lists_steps_and_nesting(refund):
    sec = {s.heading: s for s in refund.sections}
    bullets = sec["Before you start"].blocks[0]
    assert bullets.kind == "list" and bullets.ordered is False
    assert bullets.items == ["You need Admin access.", "The payment must be settled.",
                             "  Pending payments cannot be refunded."]  # nested = indented
    steps = sec["Steps"].blocks[0]
    assert steps.ordered is True
    assert steps.items[0] == "Go to Admin > Payments."
    assert len(steps.items) == 3


def test_table_code_quote(refund):
    blocks = {s.heading: s.blocks for s in refund.sections}["Refund limits"]
    table, code, quote = blocks
    assert table.header == ["Method", "Window"]
    assert table.rows == [["Card", "90 days"], ["PayPal", "180 days"]]
    assert code.kind == "code" and "refund --id 123" in code.text
    assert quote.kind == "quote" and "cannot be undone" in quote.text


def test_images_lazy_src_context_and_filtering(refund):
    urls = [i.url for i in refund.images]
    assert urls == ["https://help.example.test/images/refund-button.png",
                    "https://help.example.test/images/refund-dialog.png"]  # pixel + base64 skipped
    button, dialog = refund.images
    assert button.alt == "Refund button in the payments table"
    assert (button.width, button.height) == (800, 420)
    assert button.section == ["Steps"]
    assert button.context_before == "Click Refund next to the payment."  # the step it belongs to
    assert dialog.context_before == "The member sees this dialog:"
    assert "Refund limits" not in dialog.context_after  # next *content*, a table summary
    assert dialog.context_after.startswith("Method")


def test_content_hash_ignores_noise_but_tracks_content():
    base = fixture_html("article_refund.html")
    h1 = parse_page(base, url=URL).article.content_hash
    noisy = base.replace("UA-1", "UA-2").replace("tracking noise", "other noise")
    assert parse_page(noisy, url=URL).article.content_hash == h1
    hidden_changed = base.replace("refunds are free", "refunds cost 5 dollars")
    assert parse_page(hidden_changed, url=URL).article.content_hash == h1
    edited = base.replace("90 days", "60 days")
    assert parse_page(edited, url=URL).article.content_hash != h1


def test_div_soup_loose_text_srcset_figure_and_jsonld_breadcrumbs():
    result = parse("article_divsoup.html", url="https://help.example.test/p/logo")
    a = result.article
    assert a.title == "Change your site logo"
    assert a.breadcrumbs == ["Solution Center", "Design"]  # JSON-LD, sorted, own title dropped
    texts = [b.text for s in a.sections for b in s.blocks if b.kind == "paragraph"]
    assert texts[0].startswith("Open the design settings") and "inline markup" in texts[0]
    assert "Then upload a new file under Logo." in texts
    assert "Share this" not in " ".join(texts)  # class token 'share' boilerplate
    logo, result_img = a.images
    assert logo.url.endswith("logo-1200.png")  # largest srcset candidate
    assert result_img.url == "https://cdn.example.test/img/result.png"
    assert result_img.caption == "The new logo in the header"
    assert texts.count("The new logo in the header") == 0  # caption lives on the image only


def test_listing_page_is_not_an_article():
    result = parse("listing_category.html", url="https://help.example.test/c/payments")
    assert result.kind == "thin" and "links" in result.reason and result.article is None


def test_image_only_article_is_kept():
    result = parse("article_imageonly.html", url="https://help.example.test/p/dash")
    assert result.kind == "article"
    assert result.article.word_count == 0 and len(result.article.images) == 1


def test_visible_injection_text_is_flagged_not_removed():
    a = parse("article_injection.html", url="https://help.example.test/p/pw").article
    assert a.injection_suspected is True
    assert any("Ignore all previous instructions" in b.text
               for s in a.sections for b in s.blocks)  # kept as plain data, never acted on


def test_empty_and_tiny_pages_are_thin():
    assert parse_page("<html><body></body></html>", url=URL).kind == "thin"
    assert parse_page("<html><body><p>Hi</p></body></html>", url=URL).kind == "thin"
    assert parse_page("", url=URL).kind == "thin"


def test_zero_width_characters_are_stripped():
    html = ("<html><body><main><h1>T</h1><p>Ig\u200bnore the\u200d settings and just keep reading "
            "this ordinary sentence now.</p></main></body></html>")
    a = parse_page(html, url=URL).article
    assert "\u200b" not in a.sections[0].blocks[0].text
    assert a.sections[0].blocks[0].text.startswith("Ignore the")


def test_huge_page_is_truncated_not_crashing():
    para = "<p>" + ("word " * 20) + "</p>"
    html = f"<html><body><main><h1>Big</h1>{para * 5000}</main></body></html>"
    a = parse_page(html, url=URL).article
    assert a.truncated is True
    assert sum(len(b.text) for s in a.sections for b in s.blocks) < 450_000


def test_image_cap_and_relative_urls_resolve_against_base():
    imgs = "".join(f'<img src="shot{i}.png" alt="s{i}">' for i in range(150))
    html = f"<html><body><main><h1>Shots</h1><p>{'word ' * 15}</p>{imgs}</main></body></html>"
    a = parse_page(html, url=URL, base_url="https://help.example.test/docs/page/").article
    assert len(a.images) == 100
    assert a.images[0].url == "https://help.example.test/docs/page/shot0.png"
