"""One rule set for how Neo V7 colors code, in every theme.

Every surface that shows code calls this module: fenced code in a reply
(``markdown.SnipFence``), new-file cards (``transcript.CodeBlockCard``), diff cards
(``transcript.DiffCard``), and the Review window (``onboarding.ReviewModal``). No
other module names a code color or a Pygments style.

Colors are never written here. Each style names a ``$neo-code-<role>`` stylesheet
variable, and each theme supplies the nine values (``tokens.PALETTES[name]["code"]``),
so switching theme recolors code that is already on screen.

The text is never altered: ``code_content(text).plain`` equals the text, and
``diff_content(lines).plain`` equals the lines joined by newlines, so copying and
selecting code still give exactly what was written.
"""

import functools

from pygments.lexers import find_lexer_class_for_filename, get_lexer_by_name
from pygments.token import Comment, Generic, Keyword, Name, Number, Operator, String
from pygments.util import ClassNotFound
from textual.content import Content, Span

# File extensions whose language Pygments does not guess the way Hotfix wants.
_EXTENSION_LANGUAGES = {
    "py": "python",
    "js": "javascript",
    "ts": "typescript",
    "tsx": "tsx",
    "json": "json",
    "md": "markdown",
    "sh": "bash",
    "tcss": "css",
    "css": "css",
    "html": "html",
}

# Pygments token type -> style. A token with no entry uses its parent type's entry, and
# a token with no styled ancestor is drawn as plain text in the theme's paper color.
CODE_STYLES = {
    Comment: "$neo-code-comment italic",
    Keyword: "$neo-code-keyword bold",
    Keyword.Constant: "$neo-code-builtin",
    Keyword.Type: "$neo-code-type",
    Operator: "$neo-code-operator",
    Operator.Word: "$neo-code-keyword bold",
    Name.Function: "$neo-code-function",
    Name.Class: "$neo-code-type bold",
    Name.Exception: "$neo-code-type",
    Name.Namespace: "$neo-code-type",
    Name.Builtin: "$neo-code-builtin",
    Name.Builtin.Pseudo: "$neo-code-builtin italic",
    Name.Constant: "$neo-code-builtin",
    Name.Variable: "$neo-code-builtin",
    Name.Decorator: "$neo-code-decorator",
    Name.Tag: "$neo-code-keyword",
    Name.Attribute: "$neo-code-function",
    String: "$neo-code-string",
    String.Doc: "$neo-code-string italic",
    String.Escape: "$neo-code-operator",
    String.Interpol: "$neo-code-operator",
    Number: "$neo-code-number",
    Generic.Heading: "$neo-code-keyword bold",
    Generic.Subheading: "$neo-code-function bold",
    Generic.Inserted: "$neo-diff-add-fg",
    Generic.Deleted: "$neo-diff-del-fg",
    Generic.Emph: "italic",
    Generic.Strong: "bold",
}


def language_for_path(path):
    """Return the Pygments language name for a file path, or ``"text"`` when unknown.

    Example: ``language_for_path("pkg/mod.py")`` is ``"python"`` and
    ``language_for_path("neo.tcss")`` is ``"css"``.
    """
    name = str(path or "")
    extension = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if extension in _EXTENSION_LANGUAGES:
        return _EXTENSION_LANGUAGES[extension]
    lexer_class = find_lexer_class_for_filename(name) if name else None
    if lexer_class is not None and lexer_class.aliases:
        return lexer_class.aliases[0]
    return "text"


@functools.lru_cache(maxsize=32)
def _lexer(language):
    """Return a cached Pygments lexer for ``language`` that leaves the text unchanged.

    ``stripnl`` and ``ensurenl`` are off so the tokens add up to exactly the text that
    was passed in, which is what keeps every span on the right characters.
    """
    try:
        return get_lexer_by_name(language or "text", stripnl=False, ensurenl=False)
    except ClassNotFound:
        return get_lexer_by_name("text", stripnl=False, ensurenl=False)


def code_token_style(token_type):
    """Return the style for a Pygments token type, walking up to its parent types."""
    node = token_type
    while node is not None:
        style = CODE_STYLES.get(node)
        if style is not None:
            return style
        node = node.parent
    return ""


def code_content(code, language=""):
    """Return ``code`` as colored content for a ``Static`` or ``Label``.

    Example: ``code_content("x = 1", "python")`` colors ``=`` as an operator and ``1``
    as a number, and its ``plain`` text is still ``"x = 1"``.
    """
    # Pygments reads "\r\n" as one newline, so it is folded first to keep offsets aligned.
    text = str(code or "").replace("\r\n", "\n")
    spans = []
    start = 0
    for token_type, value in _lexer(language).get_tokens(text):
        end = start + len(value)
        style = code_token_style(token_type)
        if style and value.strip():
            spans.append(Span(start, end, style))
        start = end
    return Content(text, spans=spans).stylize_before("$neo-paper")


def diff_line_content(line, language):
    """Return one diff line string as colored content.

    A diff line is a plain string everywhere in Neo V7, exactly as
    ``rich_repl.edit_diff_lines`` builds it: ``"+ new"``, ``"- old"``, ``"  context"``,
    and ``"..."`` between hunks. Added and removed lines keep their band color behind
    the whole line and their marker in the band's text color; the code after the
    marker gets syntax colors on top. Context lines get syntax colors and no band.
    """
    if line.startswith("@@"):
        return Content.styled(line, "$neo-ice")
    marker = line[:1]
    if marker == "+":
        code = code_content(line[1:], language).stylize_before("on $neo-diff-add-bg")
        return Content.assemble((marker, "$neo-diff-add-fg on $neo-diff-add-bg"), code)
    if marker == "-":
        code = code_content(line[1:], language).stylize_before("on $neo-diff-del-bg")
        return Content.assemble((marker, "$neo-diff-del-fg on $neo-diff-del-bg"), code)
    if marker == " ":
        return Content.assemble(marker, code_content(line[1:], language))
    # "..." between hunks, and anything unrecognized, stays muted.
    return Content.styled(line, "$neo-muted")


def diff_content(lines, path=""):
    """Return diff line strings as one colored block; ``path`` picks the language.

    Every reader of diff lines goes through this one function. A line that is not a
    string (a stray tuple from an old fixture) is coerced with ``str`` so a bad line
    shows as muted text and can never raise inside a widget.
    """
    language = language_for_path(path)
    rows = []
    for raw in lines:
        rows.append(diff_line_content(str(raw), language))
    return Content("\n").join(rows)
