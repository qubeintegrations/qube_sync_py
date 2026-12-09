"""The view-models the screens' templates render: the override contract, kept stable across
versions (README, "Styling"). The same fields as qube_rails' QuestionView, ChoiceView,
FieldView, RowsView, RowView, CellView and RunStatusView, in snake_case, with no "?" on the
booleans (plain, secondary, labelled, cell, segmented, hidden, visible).
"""
import json
import re
from typing import Any, Callable, Dict, List, Optional

from ._messages import t
from ._settings import UI_PIECES, settings

__all__ = [
    "QuestionView",
    "ChoiceView",
    "FieldView",
    "RowsView",
    "RowView",
    "CellView",
    "DetailView",
    "OptionView",
    "FactView",
    "PickedView",
    "RunStatusView",
    "ManageConnectionView",
    "ReviewLinksView",
    "ReviewLinkView",
    "STALL_REASONS",
    "qube_classes",
]


def qube_classes(piece, *base):
    # type: (str, *Any) -> str
    """The classes for a piece of the screens: its qube- classes (base), then the ui_classes
    setting's for that piece. A piece not in UI_PIECES raises."""
    if piece not in UI_PIECES:
        raise ValueError("QuBe Sync: no ui_classes piece %r" % (piece,))
    extra = settings().ui_classes.get(piece)
    names = []  # type: List[str]
    for item in list(base) + [extra]:
        if isinstance(item, (list, tuple)):
            names.extend(str(i) for i in item if i)
        elif item:
            names.append(str(item))
    return " ".join(names)


def _presence(value):
    # type: (Any) -> Optional[str]
    text = "" if value is None else str(value)
    return text if text.strip() else None


class DetailView(object):
    """One label and value row of what the question is about."""

    def __init__(self, label, value):
        # type: (Any, Any) -> None
        self.label = label
        self.value = value


class OptionView(object):
    """One of a select's options."""

    def __init__(self, value, label):
        # type: (Any, str) -> None
        self.value = value
        self.label = label


class FactView(object):
    """One fact of a record a choice is about ("Balance", "1,250.00"): label and value."""

    def __init__(self, label, value):
        # type: (Optional[str], Optional[str]) -> None
        self.label = label
        self.value = value


class QuestionView(object):
    """The open question of a run, built from the prompt QuBe Sync sent: message, details,
    choices, token, action_url, search_url, error and prompt, and refused_choice and
    refused_values when the refusal passed in is this question's (a 422 for one of its choices).
    The choices are laid out by where they show: picks, searches, alongside, forms, disclosed and
    exits (README, "Styling")."""

    def __init__(self, prompt, action_url, search_url, error=None, refusal=None):
        # type: (Dict[str, Any], str, str, Optional[str], Optional[Dict[str, Any]]) -> None
        self.prompt = prompt
        self.message = str(prompt.get("message") or "")
        self.token = str(prompt.get("token") or "")
        self.refused_choice = None  # type: Optional[str]
        self.refused_values = {}  # type: Dict[str, Any]
        if isinstance(refusal, dict) and str(refusal.get("token") or "") == self.token:
            error = error or refusal.get("message")
            self.refused_choice = str(refusal.get("choice") or "")
            values = refusal.get("values")
            self.refused_values = values if isinstance(values, dict) else {}
        self.details = [
            DetailView(row.get("label"), row.get("value")) for row in prompt.get("details") or [] if isinstance(row, dict)
        ]
        self.action_url = action_url
        self.search_url = search_url
        self.error = error
        choices = [c for c in prompt.get("choices") or [] if isinstance(c, dict)]
        self.choices = [ChoiceView(choice, n, self) for n, choice in enumerate(choices)]
        self.searches = []  # type: List[ChoiceView]
        self.alongside = []  # type: List[ChoiceView]
        self.disclosed = []  # type: List[ChoiceView]
        self._arrange()

    @classmethod
    def from_run(cls, run, action_for, error=None, refusal=None):
        # type: (Any, Callable[[Any], str], Optional[str], Optional[Dict[str, Any]]) -> Optional[QuestionView]
        """The question run is asking, or None when it isn't. action_for(run) is its question
        route; refusal is what the last refused answer left (token, choice, message, values)."""
        prompt = run.open_question if run is not None else None
        if prompt is None:
            return None
        action = action_for(run)
        return cls(prompt, action_url=action, search_url="%s/search" % action, error=error, refusal=refusal)

    @property
    def picks(self):
        # type: () -> List[ChoiceView]
        """The option rows: the offered records, a slot per search box for its picked match
        (hidden until the script fills it), then the rest."""
        offered = [c for c in self.choices if c.kind == "pick" and c.role == "pick"]
        rest = [c for c in self.choices if c.kind == "pick" and c.role != "pick"]
        return offered + [PickedView(c) for c in self.searches] + rest

    @property
    def forms(self):
        # type: () -> List[ChoiceView]
        return [c for c in self.choices if c.kind == "form" and c not in self.searches and c not in self.disclosed]

    @property
    def exits(self):
        # type: () -> List[ChoiceView]
        """The exits not beside offered records, cancel last."""
        listed = [c for c in self.choices if c.kind == "exit" and c not in self.alongside]
        return [c for c in listed if not c.cancel] + [c for c in listed if c.cancel]

    @property
    def plain(self):
        # type: () -> bool
        """Neither a pick nor a form: the choices show in one row, the first primary."""
        return not self.picks and not self.forms

    @property
    def joined_form(self):
        # type: () -> Optional[ChoiceView]
        """The one form whose button row also holds the exits: no picks, one form, and exits
        without descriptions. Else None, and the exits have a footer row of their own."""
        forms = self.forms
        if self.picks or len(forms) != 1 or any(c.description for c in self.exits):
            return None
        return forms[0]

    @property
    def offered_count(self):
        # type: () -> int
        return len([c for c in self.choices if c.kind == "pick" and c.role == "pick"])

    @property
    def matches(self):
        # type: () -> bool
        return self.offered_count > 0

    @property
    def roles(self):
        # type: () -> bool
        """Whether QuBe Sync said each choice's role (prompt.choices[].role)."""
        return any(c.role for c in self.choices)

    @property
    def error_id(self):
        # type: () -> str
        """The id of the refusal's message, which the refused choice's fields point at."""
        return "qube-error-%s" % self.token

    def divided(self, choice, n):
        # type: (Any, int) -> bool
        """Whether an "or" goes before form n: another form before it, or the picks."""
        return n > 0 or bool(self.picks)

    @staticmethod
    def mid_sentence(label):
        # type: (Any) -> str
        """A label as it reads after "or": its first letter lowercased."""
        text = "" if label is None else str(label)
        return text[:1].lower() + text[1:]

    def ui_text(self, key, **values):
        # type: (str, **Any) -> str
        """One of the kit's own words for this question (question.<key> in the messages)."""
        return t("question.%s" % key, **values)

    @property
    def form_rows(self):
        # type: () -> List[Dict[str, Any]]
        """forms with what a template that can't call divided or compare choices needs: each
        {"choice", "divided", "exits"} (exits: the joined form's)."""
        joined = self.joined_form
        return [
            {"choice": c, "divided": self.divided(c, n), "exits": self.exits if c is joined else []}
            for n, c in enumerate(self.forms)
        ]

    # Kinds and button styles. With roles: the offered records are picks, the first the one
    # primary action; a search is a form; decline and cancel are exits; an answer shows by its
    # shape. Offered records beside a decline weigh the same as it; a promoted row (a name
    # clash's "Use the existing record") leads, the forms after it behind "or <its label>…".
    def _arrange(self):
        # type: () -> None
        roles = self.roles
        for c in self.choices:
            c.arrange(_kind_by_role(c) if roles else c.kind, None)
        promoted = self._promote_rows()
        offered = [c for c in self.choices if c.kind == "pick" and c.role == "pick"]
        all_forms = [c for c in self.choices if c.kind == "form"]
        plain = not any(c.kind == "pick" for c in self.choices) and not all_forms
        promoted_first = promoted[0] if promoted else None
        if offered:
            primary = offered[0]
        elif promoted_first is not None:
            primary = promoted_first
        elif plain:
            primary = next((c for c in self.choices if not c.cancel), None)
        else:
            primary = next((c for c in all_forms if c.role != "search"), all_forms[0] if all_forms else None)
        level = bool(offered) and any(c.role == "decline" for c in self.choices)
        for choice in self.choices:
            kind = choice.kind
            if kind == "pick":
                style = ("primary" if choice is primary else "secondary") if (choice in offered or choice in promoted) else None
            elif choice is primary or (kind == "form" and promoted_first is not None):
                style = "primary"
            elif choice.cancel:
                style = "ghost"
            else:
                style = "secondary"
            if level and choice.role == "decline":
                if choice.row:
                    kind = "pick"
                style = "secondary"
            elif level and choice in offered:
                style = "secondary"
            choice.arrange(kind, style)
        self.alongside = [c for c in self.choices if level and c.role == "decline" and c.kind == "exit"]
        self.searches = [c for c in self.choices if offered and c.kind == "form" and c.role == "search"]
        for choice in self.searches:
            for field in choice.fields:
                field.make_inline()
        self.disclosed = [c for c in self.choices if promoted_first is not None and c.kind == "form" and c.role != "search"]

    # With no picks but a form, a plain choice before the first form (a name clash's "Use the
    # existing record") is an option row too. Returns those.
    def _promote_rows(self):
        # type: () -> List[ChoiceView]
        if any(c.kind == "pick" for c in self.choices):
            return []
        first_form = next((n for n, c in enumerate(self.choices) if c.kind == "form"), None)
        if first_form is None:
            return []
        promoted = [c for c in self.choices[:first_form] if not c.cancel and c.role not in ("decline", "cancel")]
        for c in promoted:
            c.arrange("pick", None)
        return promoted


def _kind_by_role(choice):
    # type: (ChoiceView) -> str
    if choice.role == "pick":
        return "pick"
    if choice.role == "search":
        return "form"
    if choice.role in ("decline", "cancel"):
        return "exit"
    return "form" if choice.fields else "exit"


class ChoiceView(object):
    """One thing the user can pick: a form of its own posting choice=<id> and data[...] to
    action_url. kind is "pick" (an option row), "form" (a choice with fields) or "exit" (none of
    these, cancel); style is its button's: "primary", "secondary", "ghost" (cancel), or None for
    a pick without a button of its own. role is QuBe Sync's (pick, search, decline, cancel,
    answer), None when the prompt has none. A choice about one record can carry title, action,
    lines and facts in place of detail."""

    ROLES = ("pick", "search", "decline", "cancel", "answer")

    def __init__(self, choice, index, question):
        # type: (Dict[str, Any], int, QuestionView) -> None
        self.id = str(choice.get("id") or "")
        self.role = None  # type: Optional[str]
        if "role" in choice:
            self.role = choice["role"] if choice["role"] in self.ROLES else "answer"
        self.label = str(choice.get("label") or "")
        self.title = _presence(choice.get("title"))
        self.action = _presence(choice.get("action"))
        self.detail = _presence(choice.get("detail"))
        self.lines = [line for line in (_presence(x) for x in (choice.get("lines") or [])) if line]
        facts = [f for f in choice.get("facts") or [] if isinstance(f, dict)]
        self.facts = [
            fact for fact in (FactView(_presence(f.get("label")), _presence(f.get("value"))) for f in facts) if fact.label and fact.value
        ]
        self.description = _presence(choice.get("description"))
        self.index = index
        self.action_url = question.action_url
        self.token = question.token
        self.refused = question.refused_choice == self.id
        self.fields = [
            FieldView.from_prompt(field, question, index, refused=self.refused)
            for field in choice.get("fields") or []
            if isinstance(field, dict)
        ]
        if self.fields:
            self.kind = "form"
        elif re.search(r":\d+\Z", self.id):
            self.kind = "pick"
        else:
            self.kind = "exit"
        self.style = None  # type: Optional[str]

    def arrange(self, kind, style):
        # type: (str, Optional[str]) -> None
        """Set by the QuestionView."""
        self.kind = kind
        self.style = style

    def detail_parts(self, text=None):
        # type: (Optional[str]) -> List[str]
        """A text's parts (QuBe Sync joins them with " · "), each but the last ending in " ·", so
        a line breaks between parts and never starts with the separator. The detail's by default."""
        source = self.detail if text is None else text
        source = "" if source is None else str(source)
        if not source:
            return []
        parts = source.split(" · ")
        return [part + " ·" if n < len(parts) - 1 else part for n, part in enumerate(parts)]

    @property
    def disclose_text(self):
        # type: () -> str
        """Its disclosure's summary: "or <its label>…"."""
        return t("question.disclose_choice", label=QuestionView.mid_sentence(self.label))

    @property
    def line_parts(self):
        # type: () -> List[List[str]]
        """Each of its lines split as detail_parts does."""
        return [self.detail_parts(line) for line in self.lines]

    @property
    def cancel(self):
        # type: () -> bool
        """A choice that ends the request: its role cancel, or without roles its id."""
        return self.role == "cancel" if self.role else self.id == "cancel"

    @property
    def secondary(self):
        # type: () -> bool
        return self.cancel

    @property
    def button_piece(self):
        # type: () -> str
        """The ui_classes piece for its button (a ghost has no host class unless ui_classes
        gives button_ghost one)."""
        if self.style == "primary":
            return "button"
        if self.style == "ghost":
            return "button_ghost"
        return "button_secondary"

    @property
    def form_id(self):
        # type: () -> str
        """Its form's id: an exit's button in another form's row names it (form=)."""
        return "qube-%s-choice-%s" % (self.token, self.index)

    @property
    def label_id(self):
        # type: () -> str
        """The id of an offered record's name, which its button is described by."""
        return "qube-%s-pick-%s%s" % (self.token, self.index, "-picked" if self.slot else "")

    @property
    def rows(self):
        # type: () -> bool
        """One of its fields is a rows field (which needs the behaviour script)."""
        return any(f.type == "rows" for f in self.fields)

    @property
    def waits_for_pick(self):
        # type: () -> bool
        """A search's submit ("Use this one"): hidden until a match is picked."""
        return self.role == "search" and any(f.type == "search" for f in self.fields)

    @property
    def row(self):
        # type: () -> bool
        """It says what it is as a row of its own (title, action, lines or facts)."""
        return self.title is not None or self.action is not None or bool(self.lines) or bool(self.facts)

    @property
    def data(self):
        # type: () -> Dict[str, str]
        """The hidden data[...] inputs its pick's form posts (a picked match's value)."""
        return {}

    @property
    def slot(self):
        # type: () -> bool
        """A slot the script fills (a search box's picked match), hidden until then."""
        return False


class PickedView(ChoiceView):
    """The row a search box under offered records shows its picked match in: an option row whose
    "Use this one" answers the search's choice with the match. Rendered empty and hidden; the
    script fills it."""

    def __init__(self, search):
        # type: (ChoiceView) -> None
        self.search = search
        self.id = search.id
        self.role = search.role
        self.label = ""
        self.title = None
        self.action = None
        self.detail = None
        self.lines = []  # type: List[str]
        self.facts = []  # type: List[FactView]
        self.description = None
        self.fields = []  # type: List[FieldView]
        self.index = search.index
        self.token = search.token
        self.action_url = search.action_url
        self.refused = False
        self.kind = "pick"
        self.style = "secondary"

    @property
    def data(self):
        # type: () -> Dict[str, str]
        return {f.input_name: "" for f in self.search.fields if f.type == "search"}

    @property
    def slot(self):
        # type: () -> bool
        return True


class FieldView(object):
    """One input: a choice's field, or a field of a rows field's record. type is "text",
    "number", "boolean", "select", "search" or "rows"; template is the piece that renders it
    (qubesync/question/fields/<type>.html). Post its value as input_name. value is what it starts
    with (a column's default, or what a refused answer had); error_id, when set, is the refusal's
    message it's described by."""

    TYPES = ("text", "number", "boolean", "select", "search", "rows")

    def __init__(
        self,
        name,
        type,
        label,
        input_name=None,
        dom_id=None,
        required=False,
        options=None,
        kind=None,
        search_url=None,
        search_field=None,
        row_key=None,
        when=None,
        rows=None,
        context="choice",
        disabled=False,
        value=None,
        error_id=None,
        optional=None,
    ):
        # type: (str, str, Any, Optional[str], Optional[str], bool, Optional[List[OptionView]], Any, Optional[str], Optional[str], Optional[str], Optional[Dict[str, Any]], Optional[RowsView], str, bool, Any, Optional[str], Optional[bool]) -> None
        if type not in self.TYPES:
            raise ValueError("QuBe Sync: no field type %r" % (type,))
        self.name = name
        self.type = type
        self.label = "" if label is None else str(label)
        self.input_name = input_name
        self.dom_id = dom_id
        self._required = required
        self.options = options or []
        self.kind = kind
        self.search_url = search_url
        self.search_field = search_field
        self.row_key = row_key
        self.when = when or {}
        self.rows = rows
        self.context = context
        self.disabled = disabled
        self.value = value
        self.error_id = error_id
        self._optional = (not required) if optional is None else optional
        self.inline = False

    @classmethod
    def from_prompt(cls, field, question, choice_index, refused=False):
        # type: (Dict[str, Any], QuestionView, int, bool) -> FieldView
        name = str(field.get("name") or "")
        input_name = "data[%s]" % name
        type = cls.type_of(field)
        rows = RowsView(field, input_name=input_name, search_url=question.search_url, question=question) if type == "rows" else None
        return cls(
            name=name,
            type=type,
            label=field.get("label") or name,
            input_name=input_name,
            dom_id="qube-%s-%s-%s" % (question.token, choice_index, name),
            required=field.get("required") is True,
            options=cls.options_of(field),
            kind=field.get("kind"),
            search_url=question.search_url,
            search_field=name,
            rows=rows,
            value=question.refused_values.get(name) if refused and type != "rows" else None,
            error_id=question.error_id if refused else None,
        )

    @staticmethod
    def type_of(field):
        # type: (Dict[str, Any]) -> str
        """What a prompt field shows as: a record a search, an enum a select, else its type."""
        if field.get("type") == "rows":
            return "rows"
        if field.get("type") == "record":
            return "search"
        if isinstance(field.get("enum"), list) and field.get("enum"):
            return "select"
        if field.get("type") in ("boolean", "number"):
            return str(field["type"])
        return "text"

    @staticmethod
    def options_of(field):
        # type: (Dict[str, Any]) -> List[OptionView]
        return [
            OptionView(e.get("value"), str(e.get("label") or e.get("value")))
            for e in field.get("enum") or []
            if isinstance(e, dict)
        ]

    @property
    def option_rows(self):
        # type: () -> List[Any]
        """(option, selected) for each option, for a template that can't call selected."""
        return [(option, self.selected(option)) for option in self.options]

    def make_inline(self):
        # type: () -> None
        """A search box under offered records: never required (its pick is a row of its own),
        and it says "Search QuickBooks…"."""
        self.inline = True

    @property
    def required(self):
        # type: () -> bool
        return self._required and not self.inline

    @property
    def placeholder(self):
        # type: () -> Optional[str]
        return t("question.search_quickbooks") if self.inline else None

    @property
    def optional(self):
        # type: () -> bool
        """Whether it may be left empty: its label says "(optional)" (not a checkbox)."""
        return self._optional and self.type not in ("boolean", "rows")

    @property
    def invalid(self):
        # type: () -> bool
        """In a refused answer: aria-invalid, described by the refusal."""
        return self.error_id is not None

    @property
    def text_value(self):
        # type: () -> str
        """value as an input's value attribute takes it ("" for None)."""
        return "" if self.value is None else str(self.value)

    def selected(self, option):
        # type: (OptionView) -> bool
        """Whether option is the one value names (a select's, or a segmented control's)."""
        return self.value is not None and str(self.value) == str(option.value)

    @property
    def template(self):
        # type: () -> str
        return "qubesync/question/fields/%s.html" % self.type

    @property
    def cell(self):
        # type: () -> bool
        """A field of a rows field's record."""
        return self.context == "cell"

    @property
    def labelled(self):
        # type: () -> bool
        """Shown with its own label: always, now that a record's fields stack."""
        return True

    @property
    def segmented(self):
        # type: () -> bool
        """A record's select of at most three options: a segmented control."""
        return self.cell and self.type == "select" and 1 <= len(self.options) <= 3


def _when_of(column):
    # type: (Dict[str, Any]) -> Dict[str, Any]
    when = column.get("when")
    return when if isinstance(when, dict) else {}


class RowsView(object):
    """A rows field (add_transaction's question about missing records): the same columns asked
    of each record, posted as data[<field>][<row key>][<column>]. columns are FieldViews, rows
    RowViews; set_all is the column "Set all to:" sets on every record, or None."""

    def __init__(self, field, input_name, search_url, question=None):
        # type: (Dict[str, Any], str, str, Optional[QuestionView]) -> None
        self.question = question
        self.name = str(field.get("name") or "")
        self.label = self.name if field.get("label") is None else str(field.get("label"))
        self.input_name = input_name
        self.search_url = search_url
        declared = [c for c in field.get("columns") or [] if isinstance(c, dict)]
        self.columns = [self._column_field(column) for column in declared]
        rows = [r for r in field.get("rows") or [] if isinstance(r, dict)]
        self.rows = [RowView(row, declared, self, n) for n, row in enumerate(rows)]

    def ui_text(self, key, **values):
        # type: (str, **Any) -> str
        """The question's words (QuestionView.ui_text), else the messages'."""
        if self.question is not None:
            return self.question.ui_text(key, **values)
        return t("question.%s" % key, **values)

    @property
    def step_text(self):
        # type: () -> str
        """The step line's words with its placeholders left for the script."""
        return self.ui_text("step", name="%{name}", position="%{position}", count="%{count}")

    def cell_field(self, column, row_key, row_index, shown, value=None):
        # type: (Dict[str, Any], str, int, bool, Any) -> FieldView
        """A column's control for one record; not required in the markup while hidden. value is
        the column's default, which starts chosen."""
        col = str(column.get("name") or "")
        prefix = re.sub(r"-+", "-", "qube-%s%s-%s" % (re.sub(r"[^A-Za-z0-9]+", "-", self.input_name), row_index, col))
        return FieldView(
            name=col,
            type=FieldView.type_of(column),
            label=column.get("label") or col,
            input_name="%s[%s][%s]" % (self.input_name, row_key, col),
            dom_id=prefix,
            required=column.get("required") is True and shown,
            options=FieldView.options_of(column),
            kind=column.get("kind"),
            search_url=self.search_url,
            search_field="%s.%s" % (self.name, col),
            row_key=row_key,
            when=_when_of(column),
            context="cell",
            disabled=not shown,
            value=value,
            optional=column.get("required") is not True,
        )

    @property
    def set_all(self):
        # type: () -> Optional[FieldView]
        """The first segmented column two records or more ask."""
        if len(self.rows) < 2:
            return None
        for column in self.columns:
            if column.type != "select" or not 1 <= len(column.options) <= 3:
                continue
            asking = [r for r in self.rows if any(c.column == column.name and c.field is not None for c in r.cells)]
            if len(asking) >= 2:
                return column
        return None

    def _column_field(self, column):
        # type: (Dict[str, Any]) -> FieldView
        col = str(column.get("name") or "")
        return FieldView(
            name=col,
            type=FieldView.type_of(column),
            label=column.get("label") or col,
            required=column.get("required") is True,
            options=FieldView.options_of(column),
            kind=column.get("kind"),
            search_url=self.search_url,
            search_field="%s.%s" % (self.name, col),
            when=_when_of(column),
            context="cell",
        )


class RowView(object):
    """One record: its cells (the columns it asks, and a value it already has) and its values
    (values_json for data-qube-values, which a column's "when" reads)."""

    def __init__(self, row, declared, rows, index=0):
        # type: (Dict[str, Any], List[Dict[str, Any]], RowsView, int) -> None
        self.key = str(row.get("key") or "")
        self.label = str(row.get("label") or self.key)
        self.detail = _presence(row.get("detail"))
        values = row.get("values")
        self.values = values if isinstance(values, dict) else {}  # type: Dict[str, Any]
        self.index = index
        self.header_id = re.sub(r"-+", "-", "qube-row-%s%s" % (re.sub(r"[^A-Za-z0-9]+", "-", rows.input_name), index))
        asks = [str(c) for c in row.get("columns") or []]
        # A column's default (one of its enum values) starts chosen in a row that asks it.
        self.defaults = {}  # type: Dict[str, Any]
        for column in declared:
            col = str(column.get("name") or "")
            if col in asks and column.get("default") is not None:
                self.defaults[col] = column["default"]
        self.cells = []  # type: List[CellView]
        for column in declared:
            col = str(column.get("name") or "")
            when = _when_of(column)
            shown = self._applies(when)
            label = str(column.get("label") or col)
            if col in asks:
                self.cells.append(
                    CellView(
                        column=col,
                        label=label,
                        field=rows.cell_field(column, self.key, index, shown, self.defaults.get(col)),
                        when=when,
                        shown=shown,
                        required=column.get("required") is True,
                    )
                )
            elif self.values.get(col) not in (None, ""):
                self.cells.append(
                    CellView(column=col, label=label, preset=self._preset(column, self.values[col]), when=when, shown=shown)
                )

    @property
    def values_json(self):
        # type: () -> str
        return json.dumps(self.values)

    @property
    def segmented_cells(self):
        # type: () -> List[CellView]
        return [c for c in self.cells if c.segmented]

    @property
    def field_cells(self):
        # type: () -> List[CellView]
        return [c for c in self.cells if not c.segmented]

    def _applies(self, when):
        # type: (Dict[str, Any]) -> bool
        chosen = dict(self.defaults, **self.values)
        for col, allowed in when.items():
            allowed = allowed if isinstance(allowed, list) else [allowed]
            if chosen.get(col) not in allowed:
                return False
        return True

    @staticmethod
    def _preset(column, value):
        # type: (Dict[str, Any], Any) -> str
        for entry in column.get("enum") or []:
            if isinstance(entry, dict) and entry.get("value") == value:
                return str(entry.get("label") or "")
        return str(value)


class CellView(object):
    """One field of a record: a field to fill, or what it already has (preset, read-only). A
    cell whose "when" doesn't hold yet is hidden, its input disabled and not required; required
    is the column's, which the script restores as it shows it."""

    def __init__(self, column, label=None, field=None, preset=None, when=None, shown=True, required=False):
        # type: (str, Optional[str], Optional[FieldView], Optional[str], Optional[Dict[str, Any]], bool, bool) -> None
        self.column = column
        self.label = label or column
        self.field = field
        self.preset = preset
        self.when = when or {}
        self.shown = shown
        self.required = required

    @property
    def when_json(self):
        # type: () -> str
        return json.dumps(self.when)

    @property
    def hidden(self):
        # type: () -> bool
        return not self.shown

    @property
    def segmented(self):
        # type: () -> bool
        return self.field is not None and self.field.segmented


# The stall reasons with words of their own (status.stalled.<reason>); any other is "other".
STALL_REASONS = ("not_checking_in", "quickbooks_unavailable")


class RunStatusView(object):
    """Where a record stands: status (SyncStatus's), state (the latest run's, or None), summary
    (a few words, for the pill), reason (why it failed or was cancelled, a sentence), detail
    (what to do about a failure), quiet_text, retry_url and redeliver_url (None when the button
    doesn't apply), error, stall (the stalled connection's reason while a sending status waits
    on it), stall_text, headline (an ended run's sentence for a person, when reason doesn't
    already say why) and with_errors (an outcome such as pushed_with_errors)."""

    def __init__(
        self,
        status,
        state=None,
        summary=None,
        reason=None,
        detail=None,
        quiet_text=None,
        retry_url=None,
        redeliver_url=None,
        error=None,
        stall=None,
        headline=None,
        with_errors=False,
    ):
        # type: (str, Optional[str], Optional[str], Optional[str], Optional[str], Optional[str], Optional[str], Optional[str], Optional[str], Optional[str], Optional[str], bool) -> None
        self.status = str(status)
        self.state = state
        self.summary = summary
        self.reason = reason
        self.detail = detail
        self.quiet_text = quiet_text
        self.retry_url = retry_url
        self.redeliver_url = redeliver_url
        self.error = error
        self.stall = stall
        self.headline = headline
        self.with_errors = with_errors
        if stall:
            self.stall_text = t("status.stalled.%s" % (stall if stall in STALL_REASONS else "other"))  # type: Optional[str]
        else:
            self.stall_text = None

    @classmethod
    def from_sync(cls, sync, retry_url_for=None, redeliver_url_for=None, error=None, connection=None):
        # type: (Any, Optional[Callable[[Any], str]], Optional[Callable[[Any], str]], Optional[str], Any) -> RunStatusView
        """From a SyncStatus. connection is the one the page is about (else the latest run's):
        while it's stalled, a sending status says why and offers no redelivery."""
        run = sync.run
        state = ("cancelled" if run.cancelled() else run.state) if run is not None else None
        failed = sync.status == "failed"
        reason = run.reason_text if run is not None and (failed or run.cancelled()) else None
        detail = run.error_detail if failed and run is not None else None
        if connection is None and run is not None:
            connection = run.connection
        stall = cls.stall_of(connection) if sync.status == "sending" else None
        stuck = run is not None and not stall and run.looks_stuck()
        headline = None
        if run is not None and run.ended() and not reason and (getattr(run, "headline", None) or "").strip():
            headline = run.headline.strip()
        retry = sync.unconfirmed or (run is not None and run.realtime_required())
        return cls(
            status=sync.status,
            state=state,
            summary=t("status.waiting_for_quickbooks") if stall else sync.summary_text,
            reason=reason,
            detail=detail,
            quiet_text=t("status.quiet") if stuck else None,
            retry_url=retry_url_for(run) if retry_url_for is not None and retry else None,
            redeliver_url=redeliver_url_for(run) if redeliver_url_for is not None and stuck else None,
            error=error,
            stall=stall,
            headline=headline,
            with_errors=run.with_errors() if run is not None else False,
        )

    @staticmethod
    def stall_of(connection):
        # type: (Any) -> Optional[str]
        """A stalled connection's reason ("other" when it gives none), or None."""
        if connection is None or getattr(connection, "status", None) != "stalled":
            return None
        return str(connection.stall_reason or "").strip() or "other"

    @property
    def visible(self):
        # type: () -> bool
        """Nothing is shown before the record is sent (the error aside)."""
        return self.status != "not_sent"

    @property
    def css_class(self):
        # type: () -> str
        names = ["qube-run-status", "qube-sync-%s" % self.status]
        if self.state:
            names.append("qube-run-%s" % self.state)
        if self.stall:
            names.append("qube-connection-stalled")
        if self.with_errors:
            names.append("qube-run-with-errors")
        return " ".join(names)


class ManageConnectionView(object):
    """A connection's actions, for the page that shows its QuickBooks status: "Set up QuickBooks
    again" (set_up_again_url) once QuBe Sync has made it and, while it's set up and not
    simulated, "Use a different company file" (company_file_url, else None). Nothing (visible
    False) for a row QuBe Sync never made: offer Connect then."""

    def __init__(self, connection, onboarding_url_for, company_file_url_for):
        # type: (Any, Callable[[Any], str], Callable[[Any], str]) -> None
        self.connection = connection
        self.connection_id = connection.id
        # "Set up QuickBooks again" once QuBe Sync has made it, set up or not (pending after a
        # company file change, or its setup cancelled); nothing for a row it never made.
        self.visible = bool(connection.set_up_again())
        self.set_up_again_url = onboarding_url_for(connection) if self.visible else None
        self.company_file_url = company_file_url_for(connection) if connection.company_file_switchable() else None


class ReviewLinkView(object):
    """One link under review: its id, text (its record, the name it was kept with and
    QuickBooks' name now) and the confirm and reject URLs."""

    def __init__(self, link, text, confirm_url, reject_url):
        # type: (Any, str, str, str) -> None
        self.link = link
        self.id = link.id
        self.text = text
        self.confirm_url = confirm_url
        self.reject_url = reject_url


class ReviewLinksView(object):
    """A connection's links the new company file has under another name, for the customer to
    settle: links (ReviewLinkViews, the oldest REVIEW_LINKS_SHOWN), connection_id, and visible
    (False when none is under review). label(record), optional, gives a record's words, else its
    model's name."""

    def __init__(self, connection, confirm_url_for, reject_url_for, label=None):
        # type: (Any, Callable[[Any, Any], str], Callable[[Any, Any], str], Optional[Callable[[Any], str]]) -> None
        from ._store import QUICKBOOKS_RECORD

        store = connection._kit_store
        rows = store.filter(
            QUICKBOOKS_RECORD,
            order=["id"],
            limit=connection.REVIEW_LINKS_SHOWN,
            connection_id=connection.id,
            review_since__not=None,
        )
        self.connection_id = connection.id
        self.links = []  # type: List[ReviewLinkView]
        for link in rows:
            record = link.record
            if label is not None and record is not None:
                words = str(label(record))
            elif record is not None:
                words = _model_name(record)
            else:
                words = str(link.qb_kind or "").replace("_", " ").capitalize()
            text = t(
                "connection.review_links.renamed",
                record=words,
                old_name="" if link.name is None else link.name,
                new_name="" if link.review_name is None else link.review_name,
            )
            self.links.append(ReviewLinkView(link, text, confirm_url_for(connection, link), reject_url_for(connection, link)))
        self.visible = bool(self.links)


def _model_name(record):
    # type: (Any) -> str
    meta = getattr(record, "_meta", None)
    name = getattr(meta, "verbose_name", None)  # Django's
    if name:
        text = str(name)
    else:
        text = re.sub(r"(?<!^)(?=[A-Z])", " ", type(record).__name__).lower()
    return text[:1].upper() + text[1:]
