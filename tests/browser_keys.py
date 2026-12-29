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

# A page 60,000 pixels tall in a window of 1440 by 900. Boxes count from the page's top.
TALL = {
    "form": {"title": "Tall", "height": 60_000, "nodes": [
        {"role": "checkbox", "label": "Keep", "checked": True, "box": [10, 10, 20, 20]},
        {"role": "radio", "label": "Monthly", "name": "plan", "checked": True, "box": [10, 40, 20, 20]},
        {"role": "radio", "label": "Yearly", "name": "plan", "box": [10, 70, 20, 20]},
        {"role": "switch", "label": "Alerts", "box": [10, 100, 20, 20]},
        {"role": "checkbox", "label": "Off", "disabled": True, "box": [10, 130, 20, 20]},
        {"role": "checkbox", "label": "Covered", "box": [100, 10, 100, 20]},
        {"role": "checkbox", "label": "Cover", "box": [140, 10, 20, 20]},
        {"role": "checkbox", "label": "Flat", "box": [300, 10, 0, 0]},
        {"role": "checkbox", "label": "Wrapped", "boxes": [[400, 10, 0, 20], [500, 10, 60, 20], [400, 40, 30, 20]]},
        {"role": "checkbox", "label": "Six hundred", "box": [10, 1480, 20, 20]},
        {"role": "checkbox", "label": "Limit", "box": [10, 20_880, 20, 20]},
        {"role": "checkbox", "label": "Beyond", "box": [10, 30_880, 20, 20]},
        {"role": "checkbox", "label": "End", "box": [10, 59_980, 20, 20]},
    ]},
    "result": PAGES["result"],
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


def point(name, x, y, expected=None):
    return name, "input_click", {"x": x, "y": y}, expected


def click(name, ref, expected=None):
    return name, "click", {"ref": ref}, expected


def scroll(name, verb="scroll", **args):
    return name, verb, args, FORM


def toggles():
    return script(
        "toggles", OPEN,
        read("before", '[e1] checkbox "Keep" (checked)', '[e2] radio "Monthly" (checked)',
             '[e3] radio "Yearly" (unchecked)', '[e4] switch "Alerts" (unchecked)', '[e5] checkbox "Off" (disabled, unchecked)'),
        click("keep", "e1"), read("off", '[e1] checkbox "Keep" (unchecked, focused)'),
        press("space", "Space"), read("on", '[e1] checkbox "Keep" (checked, focused)'),
        press("enter", "Enter"), press("letter", TYPED), read("same", '[e1] checkbox "Keep" (checked, focused)'),
        click("yearly", "e3"), press("again", "Space", verb="input_key"),
        read("group", '[e2] radio "Monthly" (unchecked)', '[e3] radio "Yearly" (checked, focused)'),
        press("tab", "Tab"), press("switch", "Space"), click("disabled", "e5"),
        read("switched", '[e4] switch "Alerts" (checked, focused)', '[e5] checkbox "Off" (disabled, unchecked)'),
        ("type", "type", {"ref": "e1", "text": CANARY}, "no_field"),
        ("reload", "open", {"url": FORM}, FORM),
        read("reset", '[e1] checkbox "Keep" (checked)', '[e2] radio "Monthly" (checked)', '[e4] switch "Alerts" (unchecked)'))


def centers():
    return script(
        "centers", OPEN, read("numbers"), click("covered", "e6"),
        read("cover", '[e6] checkbox "Covered" (unchecked)', '[e7] checkbox "Cover" (checked, focused)'),
        point("side", 105, 15), read("uncovered", '[e6] checkbox "Covered" (checked, focused)'),
        click("flat", "e8"), read("own", '[e6] checkbox "Covered" (checked, focused)', '[e8] checkbox "Flat" (checked)'),
        click("wrapped", "e9"), read("first", '[e9] checkbox "Wrapped" (checked, focused)'),
        point("second", 410, 50), read("line", '[e9] checkbox "Wrapped" (unchecked, focused)'),
        # The far element is centered in the window, so its middle is at y 450.
        click("far", "e12"), point("middle", 20, 450), read("twice", '[e12] checkbox "Beyond" (unchecked, focused)'),
        point("above", 20, 439), read("missed", '[e12] checkbox "Beyond" (unchecked)'))


def scrolling():
    return script(
        "scrolling", OPEN, point("below", 15, 1485), read("hidden", '[e10] checkbox "Six hundred" (unchecked)'),
        scroll("default"), point("six", 15, 885), read("six-hundred", '[e10] checkbox "Six hundred" (checked, focused)'),
        scroll("top", dy=-100_000), point("keep", 15, 15), read("first", '[e1] checkbox "Keep" (unchecked, focused)'),
        scroll("down", dy=100_000), point("limit", 15, 885),
        read("limited", '[e11] checkbox "Limit" (checked, focused)', '[e12] checkbox "Beyond" (unchecked)'),
        scroll("person", "input_scroll", dy=20_000), scroll("rest", "input_scroll", dy=20_000), point("end", 15, 885),
        read("bottom", '[e13] checkbox "End" (checked, focused)'),
        scroll("up", dy=-100_000), scroll("little", dy=-19_100), point("back", 15, 885),
        read("returned", '[e11] checkbox "Limit" (unchecked, focused)'))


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


def scenarios(*builders, pages=PAGES):
    batch, wanted = [], {}
    for build in builders:
        rows, expected = build()
        batch += rows
        wanted |= expected
    require(len(batch) <= 64 and len(wanted) == len(batch), "scenario batch")
    results = serve(batch, pages)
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
    scenarios(toggles, centers, pages=TALL)
    scenarios(scrolling, pages=TALL)
    print("Synthetic key names, chords, focus order, clearing, pointer input, toggles, centers, scrolling, history and refusals passed.")
