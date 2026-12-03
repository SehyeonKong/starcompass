"""Claude 답(마크다운 조금)을 안전한 HTML로. 먼저 모두 이스케이프하고, 허용한 모양만 태그로 바꾼다."""
from __future__ import annotations

import re

from markupsafe import Markup, escape


def _inline(s: str) -> str:
    s = str(escape(s))
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"\[(E?\d+)\]", r'<sup class="cite" data-cite="\1">\1</sup>', s)
    return s


def _is_prose(body: str) -> bool:
    """글 위주 블록(클로드 코드에 줄 한국어 프롬프트): 고정폭 글꼴이면 한글이 벌어져 읽기 힘들어 본문 글꼴로."""
    chars = [c for c in body if not c.isspace()]
    return bool(chars) and sum(1 for c in chars if "가" <= c <= "힣") / len(chars) >= 0.2


def render_md(text: str) -> Markup:
    out, para, lst, code = [], [], None, None

    def flush_para():
        if para:
            out.append("<p>" + "<br>".join(_inline(x) for x in para) + "</p>")
            para.clear()

    def close_list():
        nonlocal lst
        if lst:
            out.append(f"</{lst}>")
            lst = None

    for raw in (text or "").replace("\f", "\n\n").split("\n"):   # PDF 쪽 나눔(\\f)은 문단 나눔으로
        line = raw.rstrip()
        if line.lstrip().startswith("```"):
            if code is None:
                flush_para(); close_list(); code = []
            else:
                body = "\n".join(code).strip("\n")
                out.append(f'<div class="code-box{" prose" if _is_prose(body) else ""}"><pre><code>' + str(escape(body)) + '</code></pre>'
                           f'<button type="button" class="pill code-copy" data-copy="{escape(body)}">복사</button></div>')
                code = None
            continue
        if code is not None:
            code.append(raw); continue
        m_h = re.match(r"^(#{1,4})\s+(.*)$", line)
        m_ul = re.match(r"^\s*[-*•]\s+(.*)$", line)
        m_ol = re.match(r"^\s*\d+[.)]\s+(.*)$", line)
        if not line.strip():
            flush_para(); close_list()
        elif m_h:
            flush_para(); close_list()
            out.append(f"<h4>{_inline(m_h.group(2))}</h4>")
        elif m_ul or m_ol:
            flush_para()
            want = "ul" if m_ul else "ol"
            if lst != want:
                close_list(); out.append(f"<{want}>"); lst = want
            out.append(f"<li>{_inline((m_ul or m_ol).group(1))}</li>")
        elif re.fullmatch(r"\s*(-{3,}|\*{3,})\s*", line):
            flush_para(); close_list()
        else:
            close_list(); para.append(line.strip())
    if code is not None:   # 아직 오는 중인 코드 블록
        out.append("<pre><code>" + str(escape("\n".join(code))) + "</code></pre>")
    flush_para(); close_list()
    return Markup("".join(out))
