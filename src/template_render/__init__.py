"""Templates with context-aware escaping, inheritance and filters."""

from .context import ContextTracker, URL_ATTRIBUTES
from .environment import (
    DictLoader,
    Environment,
    FileSystemLoader,
    Template,
    TemplateNotFound,
)
from .escaping import (
    Context,
    Markup,
    escape,
    escape_attribute,
    escape_css,
    escape_html,
    escape_js,
    escape_url,
    is_safe_url,
)
from .expressions import (
    Expression,
    ExpressionError,
    Undefined,
    UndefinedError,
    parse_expression,
)
from .filters import DEFAULT_FILTERS, filter_names
from .lexer import TemplateSyntaxError, Token, tokenize
from .parser import ParsedTemplate, parse

__version__ = "0.1.0"

__all__ = [
    "Context",
    "ContextTracker",
    "DEFAULT_FILTERS",
    "DictLoader",
    "Environment",
    "Expression",
    "ExpressionError",
    "FileSystemLoader",
    "Markup",
    "ParsedTemplate",
    "Template",
    "TemplateNotFound",
    "TemplateSyntaxError",
    "Token",
    "URL_ATTRIBUTES",
    "Undefined",
    "UndefinedError",
    "escape",
    "escape_attribute",
    "escape_css",
    "escape_html",
    "escape_js",
    "escape_url",
    "filter_names",
    "is_safe_url",
    "parse",
    "parse_expression",
    "tokenize",
]
