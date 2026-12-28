"""Key combinations and direct input on configured synthetic pages. Usage: browser_keys.py <runner>"""
from browser import CANARY, FORM, command, serve
from wire_parts.schema import require

RESULT = "https://result.invalid"
TYPED = "\u0436"  # one typed character that no fixture page contains
SUFFIX = " placeholder \"you@example.invalid\""
PAGES = {
    "form": {"title": "Keys", "nodes": [
        {"role": "textbox", "label": "Email", "type": "email", "value": "ops@example.invalid",
         "placeholder": "you@example.invalid", "box": [10, 10, 200, 20]},
        {"role": "textbox", "label": "Password", "type": "password", "control": "field", "box": [10, 40, 200, 20]},
        {"role": "button", "label": "Off", "disabled": True, "box": [10, 70, 80, 20]},
        {"role": "button", "label": "Continue", "control": "button", "box": [10, 100, 80, 20]},
        {"role": "textbox", "label": "Tenant", "value": "locked", "readonly": True},
    ]},
    "result": {"title": "Done", "nodes": [{"role": "button", "label": "Back", "control": "button"}]},
}
SHOWN = SUFFIX + ' = "ops@example.invalid"'


def script(profile, *steps):
    """Each step is (name, verb, args, expected). Expected is an error code, or the lines a read must contain."""
    rows, wanted = [], {}
    for name, verb, args, expected in steps:
        key = f"{profile}-{name}"
        value = {"value": args["value"]} if "value" in args else {}
        rows.append(command(key, verb, profile, **{k: v for k, v in args.items() if k != "value"}) | value)
        wanted[key] = expected
    return rows, wanted


def press(name, key, expected=None, verb="press"):
    return name, verb, {"key": key}, expected


def read(name, *lines):
    return name, "read", {}, list(lines)


OPEN = ("open", "open", {"url": FORM}, None)


def focus_order():
    return script(
        "focus", OPEN,
        press("first", "Tab"), read("one", f'[e1] textbox "Email" (email, focused){SHOWN}'),
        press("wrap", "Shift+Tab"), read("five", '[e5] textbox "Tenant" (read-only, focused) = "locked"'),
        press("locked", TYPED), read("unchanged", '[e5] textbox "Tenant" (read-only, focused) = "locked"'),
        press("over", "shift+TAB"),
        read("four", '[e3] button "Off" (disabled)', '[e4] button "Continue" (focused)'),
        press("empty", "Enter", FORM), press("chord", "Ctrl+Tab"), press("arrow", "ArrowDown"),
        read("still", '[e4] button "Continue" (focused)'))


def typing():
    return script(
        "typing", OPEN, press("a", "Tab"), press("b", "Tab"),
        press("char", TYPED, verb="input_key"), read("filled", '[e2] textbox "Password" (password, focused, filled)'),
        press("shortcut", "Control+Enter", FORM), press("submit", "Return", RESULT),
        ("back", "back", {}, FORM), read("reset", '[e2] textbox "Password" (password)'),
        ("start", "back", {}, "no_history"),
        press("c", "Tab"), press("d", "Tab"), ("text", "input_type", {"text": CANARY}, FORM),
        press("all", "Meta+a"), press("erase", "Delete"),
        read("cleared", '[e2] textbox "Password" (password, focused)'), press("refused", "Enter", FORM))


def editing():
    return script(
        "editing", OPEN, read("before", f'[e1] textbox "Email" (email){SHOWN}'),
        ("clear", "type", {"ref": "e1", "text": ""}, FORM),
        read("blank", f'[e1] textbox "Email" (email, focused){SUFFIX}'),
        ("long", "type", {"ref": "e1", "text": "\u00e9" * 50_001}, "bad_request"),
        ("limit", "type", {"ref": "e1", "text": "\u00e9" * 50_000}, FORM),
        read("again", f'[e1] textbox "Email" (email, focused, filled){SUFFIX}'),
        ("secret", "fill", {"ref": "e2", "field": "password", "value": CANARY}, FORM),
        press("tab", "Tab"), press("space", "Space", RESULT))


def pointer():
    def at(name, x, y, expected=None):
        return name, "input_click", {"x": x, "y": y}, expected
    return script(
        "pointer", OPEN, at("email", 15, 15), read("one", f'[e1] textbox "Email" (email, focused){SHOWN}'),
        at("off", 15, 75), read("disabled", f'[e1] textbox "Email" (email, focused){SHOWN}'),
        at("blank", 900, 900), read("blur", f'[e1] textbox "Email" (email){SHOWN}'),
        ("lost", "input_type", {"text": CANARY}, FORM), read("nothing", '[e2] textbox "Password" (password)'),
        at("left", -1, 5, "bad_request"), at("far", 5, 10_001, "bad_request"),
        ("missing", "input_click", {"x": 5}, "bad_request"), at("edge", 10_000, 10_000, FORM),
        at("password", 15, 45), ("text", "input_type", {"text": CANARY}, FORM), at("go", 15, 105, RESULT))


def refusals():
    return script(
        "refusals", ("closed", "press", {"key": "Tab"}, "session_lost"), OPEN,
        press("unknown", CANARY, "bad_request"), press("modifier", "Hyper+x", "bad_request"),
        press("none", "", "bad_request"), press("dangling", "Shift+", "bad_request", verb="input_key"),
        press("plus", "Shift++"), ("verb", "input_future", {}, "bad_request"),
        ("result", "open", {"url": RESULT}, RESULT),
        ("front", "open", {"url": ""}, RESULT), ("other", "open", {"url": FORM, "keep": True}, FORM),
        ("focus", "press", {"key": "Tab"}, FORM), ("kept", "open", {"url": FORM, "keep": True}, FORM),
        read("same", f'[e1] textbox "Email" (email, focused){SHOWN}'))


def scenarios(*builders):
    batch, wanted = [], {}
    for build in builders:
        rows, expected = build()
        batch += rows
        wanted |= expected
    require(len(batch) <= 64 and len(wanted) == len(batch), "scenario batch")
    results = serve(batch, PAGES)
    for name, expected in wanted.items():
        result = results[name]
        require(TYPED not in str(result), "typed character echoed by " + name)
        if isinstance(expected, str) and not expected.startswith("https://"):
            require(not result["ok"] and result.get("error") == expected, "refusal " + name)
            continue
        require(result["ok"], "outcome " + name)
        if isinstance(expected, str):
            require(result["url"] == expected, "page after " + name)
        elif expected:
            lines = result["text"].split("\n")
            require(all(line in lines for line in expected), "outline " + name)


if __name__ == "__main__":
    scenarios(focus_order, typing, pointer)
    scenarios(editing, refusals)
    print("Synthetic key names, chords, focus order, clearing, pointer input, history and refusals passed.")
