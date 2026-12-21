# template-render

A template engine that escapes each value for **where it lands in the
document** rather than for HTML and hoping — with inheritance, includes,
filters, and an expression language that cannot call anything.

## Problem

Escaping everything as HTML text is correct in exactly one of the five places
a value can appear in an HTML document:

| Position | What HTML escaping does |
| -------- | ----------------------- |
| `<p>{{ x }}</p>` | Correct. |
| `<a href="{{ x }}">` | Nothing. `javascript:alert(1)` contains no character it touches. |
| `<a onclick="{{ x }}">` | Nothing useful. The value is JavaScript. |
| `<script>var a = {{ x }}</script>` | Nothing. A value containing `</script>` ends the block. |
| `<p style="{{ x }}">` | Nothing. `url(...)` and `expression(...)` survive intact. |

The template author is the wrong person to ask, because the line they are
writing usually does not say which case applies. So the engine works it out
from the template itself.

## Install

```bash
pip install -e ".[dev]"
```

Requires Python 3.10+. No runtime dependencies.

## Usage

```python
from template_render import DictLoader, Environment

env = Environment(DictLoader({"page.html": "<p>{{ user.name }}</p>"}))
env.render("page.html", user={"name": "Ana"})
```

One hostile value, four positions, four different escapes:

```python
env.render_string(
    '<p>{{ x }}</p>'
    '<a href="{{ x }}" title="{{ x }}">y</a>'
    '<script>var a = {{ x }};</script>',
    {"x": '"><script>alert(1)</script>'},
)
```

```html
<p>&quot;&gt;&lt;script&gt;alert(1)&lt;/script&gt;</p>
<a href="about:blank" title="&quot;&gt;&lt;script&gt;...">y</a>
<script>var a = "\"\u003e\u003cscript\u003ealert(1)\u003c/script\u003e";</script>
```

Nothing in the template said which was which.

### Language

```jinja
{% extends "base.html" %}

{% block body %}
  <h1>{{ category }}</h1>
  {% if products %}
    {%- for row in products | batch(2) %}
      {%- for p in row %}
        <a href="{{ p.url }}">{{ p.name | truncate(24) }}</a>
        <em>{{ p.stock }} item{{ p.stock | pluralise }}</em>
      {%- endfor %}
    {%- endfor %}
    <p>{{ products | length }} products, {{ products | sum('stock') }} in stock,
       cheapest {{ products | sort('price') | first | attr('name') }}</p>
  {% else %}
    <p>Nothing here yet.</p>
  {% endif %}
  {% include "footer.html" ignore missing %}
{% endblock %}
```

Tags: `if` / `elif` / `else`, `for` / `else`, `block`, `extends`, `include`,
`set`, `with`. Whitespace control with `{%- ... -%}`. 41 filters. Inside a
`for`, `loop` carries `index0`, `index1`, `first`, `last`, `length`,
`revindex`, `even`, `odd` and `cycle`.

### Loaders

```python
Environment(DictLoader({"a.html": "..."}))
Environment(FileSystemLoader(["templates", "themes/default"]))
Environment(FileSystemLoader("templates"), strict=True, globals={"site": "Shop"})
```

## Decisions worth knowing

**The escaping context comes from the template, not the author.** The lexer
runs a markup scanner alongside tokenising and records, for every `{{ }}`,
whether it lands in element text, a quoted attribute, a URL attribute, an
event handler, a `<script>` block or a `<style>` block.

**A value in an *unquoted* attribute is refused at parse time.** No escaping
can make `<img src={{ u }}>` safe: the value can end the attribute with a
space and add an `onerror` of its own. The error says to quote the attribute.

**A URL with an executable scheme becomes `about:blank`, not an exception.**
A page that 500s because one user's profile holds a hostile link is a worse
outcome than a page with one dead link — and the dead link is visible in
review, while the exception is only visible in production. The scheme check
normalises whitespace and control characters first, because
`java\tscript:` is a scheme to a browser and an opaque string to a prefix
test.

**Script values are serialised as JSON.** A quoted-and-escaped string still
ends the element early if it contains `</script>`: the HTML parser wins over
the JavaScript parser every time. `<`, `>`, `&`, U+2028 and U+2029 are
escaped for that reason.

**CSS is an allowlist of both characters and function names.** The characters
alone admit every call there is — letters and parentheses are all
`expression(alert(1))` needs — which was a real hole. `:` and `;` *are*
allowed, since a style attribute holds a declaration list and rejecting them
rejected `color: red`; braces, at-signs, quotes and backslashes stay out.

**`None` renders as empty, not as `"None"`.** A missing middle name printing
the word "None" in a letter is the most common template bug there is, and no
caller has ever wanted it.

**`Markup` survives assembly.** `+`, `join`, `format` and `%` all escape
their *arguments* and return `Markup`, because the usual failure is safe
markup losing its marking halfway through a join and being escaped into
visible tag soup.

**Values already escaped for a context are not escaped again.** A real bug:
`tojson`'s output was serialised a second time, so the page received a JSON
*string* containing JSON and every read of it indexed a character.

**Expressions are parsed, not evaluated.** The grammar has no production for
a function call and refuses any attribute beginning with `_`, so
`{{ ''.__class__.__mro__ }}` is a syntax error rather than a sandbox escape.
Templates are often editable by people who cannot deploy code.

**A missing value is `Undefined`, which renders empty and chains.**
`{{ a.b.c }}` with no `a` is empty, not an exception: one missing optional
field must not take down the page. `strict=True` turns every use into an
error, which is the right setting for a test suite and the wrong one for a
page being served.

**`user.name` works whether `user` is a dict or an object**, and a key is
never shadowed by a method of the same name — `items.count` on a dict means
the key.

**`for` has an `else`.** "Nothing to show" is the most common branch in a real
template and the one most often forgotten when the language lacks it.

**A loop variable does not leak.** A template that renders differently after a
loop ran is impossible to reason about.

**`loop.even` counts from one**, because a template numbers rows from one.

**Every block error names the line that opened it.** "Template ends without
endif" sends the reader to the bottom of the file; the line of the unclosed
`if` is the answer.

**An unclosed `{{` is a syntax error.** Without the check the template prints
`{{ user.name` to the page, which looks like a data problem and sends whoever
sees it looking in entirely the wrong place.

**`{% extends %}` must come first, blocks may not be declared twice, and an
inheritance loop is refused.** Each of the three otherwise fails somewhere
that does not mention templates.

**A traversing template name is refused by the filesystem loader.**
`{% include request.page %}` would otherwise read any file the process can.

**A template that includes itself is stopped at depth 24**, rather than
recursing until the interpreter dies and leaves a stack trace naming no
template.

**Rendering appends to a list and joins once.** Repeated `+=` on a string is
quadratic, which shows up on exactly the thousand-row table you wrote the
engine for.

## Architecture

| Module           | Responsibility                                          |
| ---------------- | ------------------------------------------------------- |
| `escaping.py`    | The five escapers, and the `Markup` type.                |
| `context.py`     | The markup scanner that classifies a position.           |
| `expressions.py` | The expression language: tokens, grammar, evaluation.    |
| `lexer.py`       | Splitting a template, with the context of each output.    |
| `parser.py`      | Tokens to tree, and every definition-time check.          |
| `nodes.py`       | The tree, and how each node renders.                      |
| `filters.py`     | The 41 filters a template may apply.                      |
| `environment.py` | Loaders, caching, inheritance, rendering.                 |

```
src/template_render/
    __init__.py  escaping.py  context.py  expressions.py
    lexer.py     parser.py    nodes.py    filters.py   environment.py
tests/
    test_escaping.py  test_expressions.py  test_filters.py  test_rendering.py
```

## Tests

```bash
pytest
```

351 tests. Bugs they and the demo caught:

- **`</script>` returned the scanner to the script block**, so every value
  after a script element was escaped as JavaScript instead of HTML.
- **The CSS allowlist admitted any function call.** Letters and parentheses
  are all `expression(alert(1))` and `url(data:...)` need.
- **The CSS allowlist rejected `color: red`**, which is the only thing anyone
  puts in a style attribute.
- **`tojson` was double-encoded**, producing a JSON string containing JSON.
- **An unterminated block reported the end of the file**, not the line of the
  tag that opened it.
- **`{% include %}` without a loader reported a missing template**, because
  the clearer check for a missing loader was unreachable.
- **`pluralise(-1)` was singular**, from comparing the absolute value.

## Known limitations

- **No `{{ super() }}`.** A child block replaces its parent's; it cannot wrap
  it.
- **No macros and no `import`.** `include` plus `with` covers much of it, but
  not a parameterised fragment.
- **No `{% raw %}`.** A template that needs to print `{{` literally cannot.
- **No `is` tests** (`{% if x is divisibleby(3) %}`) — only filters.
- **No internationalisation.** `pluralise` implements the English rule; there
  is no message catalogue and no plural-form selection per language.
- **No compilation.** Templates are interpreted over the tree, not compiled
  to Python, so this is slower than an engine that does.
- **No async rendering** and no streaming — `render` returns a whole string.
- **The markup scanner is a scanner, not a parser.** Positions it cannot
  classify fall back to HTML escaping, which is safe in element text and
  never worse than escaping nothing, but a template that constructs tag names
  or attribute names from variables is outside what it models.
- **Percent-decoding is never applied.** URLs are escaped on the way out and
  assumed already decoded on the way in.

## License

MIT — see [LICENSE](LICENSE).
