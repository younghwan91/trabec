"""The Korean words of the page: one thing has one word, and a particle joins the word before it.

Read are the string literals of the scripts and of dashboard/**/*.py, the literals of their patterns
(retired words only) and the text and attributes of the markup; never comments or docstrings. A
sentence that only matches an old record on disk is marked on its line: `old words`."""

import ast
import re
from html.parser import HTMLParser
from pathlib import Path

DASHBOARD = Path(__file__).resolve().parents[2] / "dashboard"
HANGUL = re.compile(r"[가-힣]")
OLD = "old words"  # in a comment on the line: the text is there to match what is already written

# pattern -> the word to write
RETIRED = {
    r"(?<!3D )출력 검사": "FEM 확인 (출력 is 3D printing)",
    r"거절": "거부, or what happened: 막혀, 받지 않았습니다",
    r"0/1 형상|0/1로 확정한 형상": "0/1 설계",
    r"시간 초과|시간 제한": "제한 시간 (제한 시간 220초 초과); the optimiser's own: 시간 상한",
    r"견주|견줘|견준": "비교",
    r"닿지 못|서버에 연결하지 못": "서버가 응답하지 않습니다",
    r"기다리는 일": "정할 것",
    r"조건 목록": "장면 목록",
    r"조건에 맞는|조건 (?:모두 |하나씩 )?지우기": "필터 (조건 = loads and supports)",
    r"기존 패스키": "등록된 패스키",
    r"시점 초기화": "처음 시점으로",
    r"제출 중": "준비 중",
    r"묶음 (?:\d|\{\})": "N건 합계",
    r"실행 창": "실행 기록",
    r"(?:찬|굳은|흐린|이상인) 칸|칸 수\b|칸 표시|칸으로 많": "셀 (칸 = a form field)",
}
PARTICLE = (
    "이|가|은|는|을|를|으로|로|와|과|에|에서|에게|의|도|만|부터|까지|보다|처럼|마다|이나|나"
    "|여야|이어야"
)
# how a sentence is written; `{}` stands for a value filled in at run time
FORM = {
    rf"[A-Za-z0-9)\]}}] (?:{PARTICLE})(?![가-힣\w])": "no space before a particle",
    r"\((?:으|이)\)[가-힣]|[을를이가은는와과]\([을를이가은는와과]\)": "one, by the last sound",
    r"보여 ?드[리립]": "보여 줍니다; of what is not drawn: 그리지 않습니다",
    r"[\d}] 초(?!안|록|기|과)": "a number joins its unit: 30초",
}


def _js_literals(src: str, line: int = 1):
    """(line, kind, text) of every string, template and regular expression in `src`; what a template
    fills in becomes `{}` and is read by itself."""
    i, n, last = 0, len(src), ""  # last: the last significant character or word
    while i < n:
        c = src[i]
        if c == "\n":
            line += 1
            i += 1
        elif c.isspace():
            i += 1
        elif src.startswith("//", i):
            i = (src.find("\n", i) + n + 1) % (n + 1)
        elif src.startswith("/*", i):
            end = src.index("*/", i) + 2
            line += src.count("\n", i, end)
            i = end
        elif c in "\"'":
            m = re.compile(rf"{c}((?:\\.|[^\\{c}])*){c}", re.S).match(src, i)
            yield line, "text", m.group(1)
            line += m.group(0).count("\n")
            i, last = m.end(), c
        elif c == "`":
            start, out, i = line, [], i + 1
            while src[i] != "`":
                if src[i] == "\\":
                    out.append(src[i : i + 2])
                    i += 2
                elif src.startswith("${", i):
                    end = _closing(src, i + 2)
                    yield from _js_literals(src[i + 2 : end], line)
                    line += src.count("\n", i, end)
                    out.append("{}")
                    i = end + 1
                else:
                    line += src[i] == "\n"
                    out.append(src[i])
                    i += 1
            yield start, "text", "".join(out)
            i, last = i + 1, c
        elif c == "/" and (not last or last in "(,=:[!&|?{};+>" or last in ("return", "typeof")):
            m = re.compile(r"/((?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\n\[])+)/\w*").match(src, i)
            yield line, "pattern", m.group(1).replace("\\/", "/")
            i, last = m.end(), "/x"
        else:
            m = re.compile(r"[\w$]+|.").match(src, i)
            i, last = m.end(), m.group(0)


def _closing(src: str, i: int) -> int:
    """Where the `}` stands that ends the template value starting at `i`."""
    depth = 0
    while True:
        c = src[i]
        if c in "\"'":
            i = re.compile(rf"{c}(?:\\.|[^\\{c}])*{c}", re.S).match(src, i).end()
            continue
        if c == "`":
            i += 1
            while src[i] != "`":
                fills, step = src.startswith("${", i), 1 + (src[i] == "\\")
                i = _closing(src, i + 2) + 1 if fills else i + step
        elif c == "}" and not depth:
            return i
        depth += (c == "{") - (c == "}")
        i += 1


def _py_literals(src: str):
    tree = ast.parse(src)
    skip = {id(x.value) for x in ast.walk(tree) if isinstance(x, ast.Expr)}  # docstrings
    for x in ast.walk(tree):
        if isinstance(x, ast.JoinedStr):
            skip.update(id(v) for v in x.values)
            yield (
                x.lineno,
                "text",
                "".join(str(v.value) if isinstance(v, ast.Constant) else "{}" for v in x.values),
            )
        elif isinstance(x, ast.Constant) and isinstance(x.value, str) and id(x) not in skip:
            yield x.lineno, "text", x.value


class _Markup(HTMLParser):
    def __init__(self):
        super().__init__()
        self.found, self.code = [], None

    def handle_starttag(self, tag, attrs):
        self.code = tag if tag in ("script", "style") else None
        self.found += [(self.getpos()[0], "text", v) for _, v in attrs if v]

    def handle_endtag(self, tag):
        self.code = None

    def handle_data(self, data):
        if not self.code:
            self.found.append((self.getpos()[0], "text", data))


def _markup(src: str):
    p = _Markup()
    p.feed(src)
    return p.found


READERS = {".js": _js_literals, ".py": _py_literals, ".html": _markup}


def faults(src: str, suffix: str) -> list[tuple[int, str, str, str]]:
    """(line, what stands there, what to write, the whole text) of every word that has gone."""
    lines, out = src.split("\n"), []
    for line, kind, text in READERS[suffix](src):
        if not HANGUL.search(text) or OLD in lines[line - 1]:
            continue
        for pattern, better in (RETIRED if kind == "pattern" else RETIRED | FORM).items():
            for m in re.finditer(pattern, text):
                out.append((line, m.group(0), better, " ".join(text.split())[:90]))
    return sorted(out)


def test_the_page_says_one_thing_with_one_word():
    files = [p for s in READERS for p in DASHBOARD.rglob(f"*{s}") if "vendor" not in p.parts]
    assert len(files) > 30
    found = [
        f'{p.relative_to(DASHBOARD.parent)}:{line}: "{was}" -> {better}   in: {text}'
        for p in sorted(files)
        for line, was, better, text in faults(p.read_text(), p.suffix)
    ]
    assert not found, f"{len(found)} places\n" + "\n".join(found)


def test_the_check_reads_what_the_reader_reads():
    """Strings, templates (nested, too), patterns and markup are read; comments, docstrings and
    marked old sentences are not; a determiner and a draft are no faults."""
    js = r"""
    // 시간 초과 (a comment)
    const a = "시간 초과", b = `${x ? `${y} 를` : "FEM 으로"} 끝`, half = n / 2 / 3;
    const c = [/^시간 초과/, 1], d = /^시간 초과/;  // old words
    const e = /[/"]0\/1 형상/.test(t);  /* 거절 */
    const f = ["https://x.y 끝", "30 초 안에", "1 초안", "셀 (칸) 이 아닌", "이 실행은 이 장면"];
    """
    assert {(n, w) for n, w, *_ in faults(js, ".js")} == {
        (3, "시간 초과"), (3, "M 으로"), (3, "} 를"), (5, "0/1 형상"), (6, ") 이"), (6, "0 초"),
    }  # fmt: skip
    py = '"""거절"""\nx = f"{n} 초 안에"  # 거절\ny = "YAML 을"\nz = "거절"  # old words\n'
    assert [(n, w) for n, w, *_ in faults(py, ".py")] == [(2, "} 초"), (3, "L 을")]
    html = '<!-- 거절 -->\n<b title="기존 패스키">scene 을</b><script>"거절"</script>'
    assert [(n, w) for n, w, *_ in faults(html, ".html")] == [(2, "e 을"), (2, "기존 패스키")]
