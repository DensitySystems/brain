"""Proofs for lane 11: answers stay readable while they are still arriving."""

from __future__ import annotations

import random
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from brain_cli.contracts import PLAIN, Style, cells  # noqa: E402
from brain_cli.render.highlight import highlight  # noqa: E402
from brain_cli.render.markdown import Markdown, render  # noqa: E402
from brain_cli.render.wrap import CONTINUATION, cut, hard_rows, plain_layout, wrap  # noqa: E402

MARK = Style("hint")


def plain(lines: list) -> str:
    return "\n".join("".join(text for text, _style in line) for line in lines)


def row_width(line: tuple) -> int:
    return sum(cells(text) for text, _style in line)


def pieces_of(text: str, mode: str, seed: int = 0) -> list[str]:
    if mode == "whole":
        return [text]
    if mode == "char":
        return list(text)
    rng = random.Random(seed)
    out: list[str] = []
    index = 0
    while index < len(text):
        step = rng.randint(1, 7)
        out.append(text[index:index + step])
        index += step
    return out


def fed(text: str, width: int, mode: str, seed: int = 0) -> list:
    document = Markdown(width)
    for piece in pieces_of(text, mode, seed):
        document.feed(piece)
    return document.lines()


def source_lines(lines: list) -> list[str]:
    """Code with continuation marks removed. Wrapped rows join; others end a line."""
    rows: list[str] = []
    current: list[str] = []
    for line in lines:
        continued = False
        parts: list[str] = []
        for text, style in line:
            if text == CONTINUATION and style == MARK:
                continued = True
                continue
            parts.append(text)
        current.append("".join(parts))
        if not continued:
            rows.append("".join(current))
            current = []
    if current:
        rows.append("".join(current))
    return rows


class WrapTests(unittest.TestCase):
    def test_cut_adds_the_mark_only_when_shortened(self) -> None:
        self.assertEqual(cut("hello", 10), "hello")
        self.assertEqual(cut("hello", 5), "hello")
        self.assertEqual(cut("hello", 4), "h...")
        fitted = cut("日日日", 5)
        self.assertLessEqual(cells(fitted), 5)
        self.assertTrue(fitted.endswith("..."))

    def test_wrap_keeps_wide_characters_whole(self) -> None:
        rows = plain_layout("日日日", 5)
        shown = [ "日日日"[start:end] for start, end in rows]
        self.assertEqual(shown, ["日日", "日"])
        for start, end in rows:
            self.assertLessEqual(cells("日日日"[start:end]), 5)
        accent = wrap((("cafe\u0301 menu", PLAIN),), 6)
        self.assertTrue(all(row_width(line) <= 6 for line in accent))
        self.assertIn("e\u0301", plain(accent))

    def test_wrap_breaks_on_words_and_hangs(self) -> None:
        rows = wrap((("hello world", PLAIN),), 8)
        self.assertEqual(plain(rows), "hello\nworld")
        hung = wrap((("- ", PLAIN), ("hello world", PLAIN)), 10, hang=2)
        self.assertEqual(plain(hung), "- hello\n  world")
        self.assertTrue(all(row_width(line) <= 10 for line in hung))

    def test_code_keeps_its_spaces(self) -> None:
        code = Style("code")
        rows = wrap(((("say  hi  there"), code),), 8)
        self.assertEqual("".join(plain(rows).split("\n")), "say  hi  there")
        self.assertNotIn("say hi", plain(rows))

    def test_long_word_is_split_not_lost(self) -> None:
        word = "a" * 23
        rows = wrap(((word, PLAIN),), 10)
        self.assertEqual("".join(plain(rows).split("\n")), word)
        self.assertTrue(all(row_width(line) <= 10 for line in rows))

    def test_plain_layout_matches_growing_prefixes(self) -> None:
        rng = random.Random(11)
        alphabet = "abc def gh日\u0301 "
        for _ in range(40):
            text = "".join(rng.choice(alphabet) for _ in range(rng.randint(1, 80)))
            width = rng.randint(4, 20)
            whole = [text[start:end] for start, end in plain_layout(text, width)]
            grown: list[str] = []
            source = ""
            for char in text:
                source += char
                grown = [source[start:end] for start, end in plain_layout(source, width)]
            self.assertEqual(grown, whole)
            self.assertTrue(all(cells(row) <= width for row in whole))

    def test_hard_rows_round_trip(self) -> None:
        text = "    return " + ("x" * 40)
        rows = hard_rows([(text, Style("code"))], 12)
        self.assertTrue(all(row_width(line) <= 12 for line in rows))
        self.assertEqual("".join(source_lines(rows)), text)
        self.assertTrue(any(text == CONTINUATION for line in rows for text, _style in line))


class HighlightTests(unittest.TestCase):
    def test_join_is_exact_for_every_language(self) -> None:
        samples = {
            "python": 'def hi():\n    """note"""\n    return f"a {1}"  # tail\n',
            "js": "const n = 1; // hi\nlet s = `a${1}`;\n/* block */\n",
            "ts": "type T = string;\nexport const n: number = 1;\n",
            "sh": "if true; then\n  echo 'a b' # note\nfi\n",
            "json": '{"a": 1, "b": null}\n',
            "yaml": "name: ada\ncount: 3 # n\n",
            "toml": 'title = "brain"\nenabled = true\n',
            "html": "<p class='x'>Hi</p>\n<!-- note -->\n",
            "css": "@media screen {\n  color: #fff; /* a */\n}\n",
            "sql": "select 1 from t where a = 'x'; -- n\n",
            "go": "func main() {\n  s := `raw`\n}\n",
            "rust": "fn main() {\n  let n = 1; // a\n}\n",
            "c": "int main(void) {\n  return 0; /* a */\n}\n",
            "diff": "--- a/x\n+++ b/x\n@@ -1 +1 @@\n-old\n+new\n",
            "nope": "not a language\n",
        }
        for language, text in samples.items():
            spans = highlight(text, language)
            self.assertEqual("".join(piece for piece, _style in spans), text, language)

    def test_python_tokens_and_unknown_stays_plain(self) -> None:
        spans = highlight("return 1  # no", "python")
        roles = {(piece, style.role, style.bold, style.dim) for piece, style in spans}
        self.assertIn(("return", "head", True, False), roles)
        self.assertTrue(any(style.role == "brand" for _piece, style in spans))
        self.assertTrue(any(style.dim and style.role == "hint" for _piece, style in spans))
        plain_spans = highlight("return 1", "not-a-lang")
        self.assertEqual(plain_spans, [("return 1", Style("code"))])

    def test_diff_add_and_remove(self) -> None:
        spans = highlight("-old\n+new\n", "diff")
        self.assertEqual(spans[0][1].role, "remove")
        self.assertEqual(spans[2][1].role, "add")

    def test_random_bytes_are_not_dropped(self) -> None:
        rng = random.Random(3)
        alphabet = "abc_*`'\"#/{}[]<> \n\\日"
        for language in ("python", "javascript", "html", "diff", "rust", ""):
            text = "".join(rng.choice(alphabet) for _ in range(200))
            spans = highlight(text, language)
            self.assertEqual("".join(piece for piece, _style in spans), text)


ANSWERS = [
    "The bug is in the parser. It drops the last byte when the buffer is full.\n",
    "# What changed\n\nThe reader now keeps the last line.\n",
    "Use **bold** and *italic* in the same note.\n",
    "Run `brain doctor` before you file it.\n",
    "See [the note](https://example.com/notes/a) for the rest.\n",
    "> A quote can hold **one** idea.\n> And a second line.\n",
    "- first\n  - nested item\n- second\n",
    "1. read the file\n2. change one line\n3. stop\n",
    "---\n\nA rule, then a sentence.\n",
    "```python\ndef hi():\n    return 1\n```\n",
    "```js\nconst n = 1;\n// not closed yet\n",
    "| Name | Age |\n| --- | --- |\n| Ada | 36 |\n| Lin | 41 |\n",
    "A wide line: " + ("日" * 30) + " and cafe\u0301.\n",
    "Unclosed **stars stay stars and the word hello remains.\n",
    "A broken [link](https://example.com/missing keeps every word.\n",
    "<b>not bold</b> is shown as text, tags and all.\n",
    "```sh\nif true; then\n  echo 'keep  spaces'\nfi\n```\n",
    "```diff\n-removed line\n+added line\n```\n",
    "```json\n{\"ok\": true, \"n\": 2}\n```\n",
    "    indented but still a paragraph of words.\n",
    "Hard break here.  \nNext line stands alone.\n",
    "One longword" + ("x" * 50) + " in a sentence of ordinary words.\n",
    "## Smaller heading\n\nThen a list:\n\n- alpha\n- beta\n",
    "> > nested quote with a [word](https://example.com/b)\n",
    "```toml\ntitle = \"brain\"\ncount = 3\n```\n",
    "```sql\nselect id from threads where id = 'a b';\n```\n",
    "```go\nfunc main() {\n\tprintln(\"hi\")\n}\n```\n",
    "```rust\nfn main() { let n = 1; }\n```\n",
    "```c\nint main(void) { return 0; }\n```\n",
    "Mixed.\n\n# Title\n\n- one\n  - two\n\n> quoted\n\n```python\nx = 1\n```\n\n| A | B |\n| --- | --- |\n| c | d |\n\n---\n\nDone.\n",
]


class MarkdownTests(unittest.TestCase):
    def test_unclosed_stars_stay_literal_until_they_close(self) -> None:
        document = Markdown(40)
        document.feed("say **hello")
        self.assertNotIn(True, [style.bold for line in document.lines() for _text, style in line])
        self.assertIn("hello", plain(document.lines()))
        document.feed("**")
        self.assertTrue(any(style.bold for line in document.lines() for _text, style in line))

    def test_unclosed_fence_is_already_code(self) -> None:
        lines = render("```python\n    return 1\n", 40)
        self.assertIn("    return 1", plain(lines))
        self.assertTrue(any(style.role == "code" or style.role == "head" for line in lines for _t, style in line))

    def test_fence_copies_back(self) -> None:
        body = "    def hi():\n        return 'a  b'\n" + ("z" * 50) + "\n"
        text = "```python\n" + body + "```\n"
        lines = render(text, 16)
        got = "\n".join(source_lines(lines))
        if body.endswith("\n"):
            got += "\n"
        self.assertEqual(got, body)
        self.assertTrue(all(row_width(line) <= 16 for line in lines))

    def test_table_shrinks_and_stacks(self) -> None:
        text = "| Name | Location |\n| --- | --- |\n| Ada Lovelace | London office |\n"
        wide = render(text, 60)
        self.assertTrue(any("|" in plain([line]) for line in wide))
        self.assertTrue(all(row_width(line) <= 60 for line in wide))
        narrow = render(text, 20)
        shown = plain(narrow)
        self.assertIn("Name:", shown)
        self.assertIn("Ada Lovelace", shown)
        self.assertNotIn("|", shown)
        self.assertTrue(all(row_width(line) <= 20 for line in narrow))

    def test_lists_quotes_links_and_html(self) -> None:
        text = "- outer\n  - inner\n\n1. one\n\n> quoted **bit**\n\nSee [docs](https://example.com/a).\n\n<b>literal</b>\n"
        shown = plain(render(text, 40))
        for word in ("outer", "inner", "one", "quoted", "bit", "docs", "literal", "b"):
            self.assertIn(word, shown)
        link = [style for line in render("[docs](https://example.com/a).", 40) for _t, style in line if style.link]
        self.assertEqual(link[0].link, "https://example.com/a")
        self.assertFalse(any(style.link for line in render("[docs](notaurl).", 40) for _t, style in line))

    def test_lines_above_the_open_block_stay(self) -> None:
        document = Markdown(30)
        document.feed("First paragraph is done.\n\n")
        frozen = document.lines()
        self.assertTrue(frozen)
        rest = "Second starts **and keeps going while the first stays."
        for char in rest:
            document.feed(char)
            got = document.lines()
            self.assertEqual(got[:len(frozen)], frozen)
            self.assertIs(got[0], frozen[0])
        document.feed("\n\nThird.\n")
        self.assertEqual(document.lines()[:len(frozen)], frozen)

    def test_an_open_paragraph_does_not_depend_on_the_split(self) -> None:
        text = "hello world " * 40 + "日" * 8 + " cafe\u0301 " + "**bold** tail"
        for width in (10, 24, 60):
            self.assertEqual(fed(text, width, "char"), fed(text, width, "whole"))
            self.assertEqual(fed(text, width, "random", 5), fed(text, width, "whole"))

    def test_resize_refits(self) -> None:
        document = Markdown(20)
        document.feed("hello world " * 5 + "\n\n```python\n" + ("x" * 30) + "\n```\n")
        wide = document.lines()
        document.resize(12)
        narrow = document.lines()
        self.assertNotEqual(plain(wide), plain(narrow))
        self.assertTrue(all(row_width(line) <= 12 for line in narrow))


class ProofTests(unittest.TestCase):
    def test_thirty_answers_agree_however_they_are_split(self) -> None:
        self.assertEqual(len(ANSWERS), 30)
        for index, answer in enumerate(ANSWERS):
            whole = fed(answer, 48, "whole")
            by_char = fed(answer, 48, "char")
            mixed = fed(answer, 48, "random", seed=index + 1)
            self.assertEqual(by_char, whole, index)
            self.assertEqual(mixed, whole, index)

    def test_nothing_wider_than_asked(self) -> None:
        samples = ANSWERS + [
            "日" * 80 + "\n\n" + "e\u0301" * 40 + "\n",
            "```python\n" + "日" * 20 + "\n    x = 1\n```\n",
        ]
        for width in range(10, 201):
            for sample in samples:
                for line in render(sample, width):
                    self.assertLessEqual(row_width(line), width, width)

    def test_broken_markdown_keeps_every_word(self) -> None:
        samples = [
            "say **hello to the room",
            "an *italic that never ends here",
            "use `code with no end",
            "```python\nvalue = 1\nstill code",
            "a broken [link](https://example.com/path keeps words",
            "stray * and _ and [ brackets",
            "<div>hello</div> there",
            "| only | one |\n| --- | --- |\n| missing",
            "> a quote\nwith no marker after",
            "---\n***\n___ not a rule in a sentence",
        ]
        for sample in samples:
            shown = plain(render(sample, 36))
            visible = "\n".join(line for line in sample.split("\n") if not line.startswith("```") and not line.startswith("~~~"))
            words = [word for word in "".join(ch if ch.isalnum() else " " for ch in visible).split() if word]
            for word in words:
                self.assertIn(word, shown, sample)

    def test_two_hundred_kilobytes_while_streaming(self) -> None:
        paragraph = ("The reader keeps each finished line and wraps the rest. " * 8) + "\n\n"
        code = "```python\n" + "".join(f"value_{index} = {index}\n" for index in range(80)) + "```\n\n"
        unit = paragraph + code
        blob = (unit * ((200_000 // len(unit)) + 1))[:200_000]
        self.assertEqual(len(blob), 200_000)
        document = Markdown(72)
        started = time.perf_counter()
        for index in range(0, len(blob), 20):
            document.feed(blob[index:index + 20])
            document.lines()
        elapsed = time.perf_counter() - started
        self.assertLess(elapsed, 2.0, elapsed)
        self.assertTrue(document.lines())


if __name__ == "__main__":
    unittest.main()
