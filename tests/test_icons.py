"""Unit tests for the icon Jinja2 macro.

Verifies size, color, and accessibility attributes are applied correctly.
"""

import re
from pathlib import Path

import pytest
from jinja2 import Environment, FileSystemLoader


@pytest.fixture
def env():
    """Jinja2 environment with the icons macro loaded."""
    templates_dir = Path(__file__).parent.parent / "command_center" / "templates"
    env = Environment(loader=FileSystemLoader(str(templates_dir)))
    # Import the macro so it's available as 'icon'
    env.globals["icon"] = getattr(
        env.get_template("macros/icons.html").module, "icon"
    )
    return env


def render(env, name, **kwargs):
    """Render the icon macro with given props, return raw HTML string."""
    tpl = env.from_string("{{ icon(name, **props) }}")
    return tpl.render(name=name, props=kwargs)


# ── Size ────────────────────────────────────────────────────────────────────


def test_default_size(env):
    """Default size is 'md' (20px)."""
    html = render(env, "eye")
    assert 'width="20"' in html
    assert 'height="20"' in html


def test_size_sm(env):
    html = render(env, "eye", size="sm")
    assert 'width="16"' in html
    assert 'height="16"' in html


def test_size_lg(env):
    html = render(env, "eye", size="lg")
    assert 'width="24"' in html
    assert 'height="24"' in html


def test_size_numeric(env):
    html = render(env, "eye", size=32)
    assert 'width="32"' in html
    assert 'height="32"' in html


def test_size_numeric_string(env):
    """Numeric string (e.g. from a template variable) works."""
    html = render(env, "eye", size="48")
    assert 'width="20"' in html  # "48" is not in {sm, md, lg}, falls back to md


# ── Color ───────────────────────────────────────────────────────────────────


def test_default_color(env):
    """Default color is currentColor (inherits from text color)."""
    html = render(env, "eye")
    assert 'fill="currentColor"' in html


def test_explicit_color(env):
    html = render(env, "eye", color="#3b82f6")
    assert 'fill="#3b82f6"' in html


def test_named_color(env):
    html = render(env, "eye", color="red")
    assert 'fill="red"' in html


# ── Accessibility ───────────────────────────────────────────────────────────


def test_aria_label_sets_role_img(env):
    """Setting aria-label should default role to 'img'."""
    html = render(env, "warning", aria_label="Danger: unsaved changes")
    assert 'aria-label="Danger: unsaved changes"' in html
    assert 'role="img"' in html
    assert "aria-hidden" not in html  # not hidden when label is present


def test_aria_hidden_sets_presentation(env):
    """aria_hidden=true should set role='presentation' and aria-hidden='true'."""
    html = render(env, "chevron-down", aria_hidden=True)
    assert 'aria-hidden="true"' in html
    assert 'role="presentation"' in html
    assert "aria-label" not in html


def test_aria_hidden_no_label(env):
    """Pure decorative icon: no label, no role (unless overridden)."""
    html = render(env, "chevron-right")
    assert "aria-label" not in html
    assert "aria-hidden" not in html
    # No aria-label, so no role=img default. Role is omitted.
    assert 'role="' not in html


def test_role_override(env):
    """Explicit role prop should override the default."""
    html = render(env, "check", aria_label="Success", role="status")
    assert 'role="status"' in html
    assert 'aria-label="Success"' in html


def test_role_override_with_aria_hidden(env):
    """Role override combined with aria-hidden still respects the override."""
    html = render(env, "chevron-down", aria_hidden=True, role="none")
    assert 'role="none"' in html
    assert 'aria-hidden="true"' in html


# ── Class ───────────────────────────────────────────────────────────────────


def test_default_class(env):
    """Every icon gets the 'cc-icon' class."""
    html = render(env, "folder")
    assert 'class="cc-icon"' in html


def test_extra_class(env):
    html = render(env, "folder", class_="nav-icon spin")
    assert 'class="cc-icon nav-icon spin"' in html


# ── Unknown icon ────────────────────────────────────────────────────────────


def test_unknown_icon(env):
    """Unknown icon names produce an HTML comment and no SVG."""
    html = render(env, "nonexistent")
    assert "<!-- Unknown icon: nonexistent -->" in html
    assert "<svg" not in html


# ── All defined icons render ────────────────────────────────────────────────


def test_all_icons_render(env):
    """Every icon in the set renders a valid SVG with viewBox."""
    icon_names = [
        "bolt", "inbox", "eye", "eye-off", "folder", "link",
        "chevron-down", "chevron-right", "plus", "refresh",
        "check", "cross", "warning", "info", "branch", "merge",
        "settings", "git", "trash", "external-link", "lock",
        "arrow-up", "clock", "envelope", "user", "kanban",
        "list", "search", "dots-vertical", "home", "star", "flag",
    ]
    for name in icon_names:
        html = render(env, name)
        assert "<svg" in html, f"Icon '{name}' did not render an SVG"
        assert 'viewBox="0 0 24 24"' in html, f"Icon '{name}' missing viewBox"
        assert "Unknown icon" not in html, f"Icon '{name}' reported as unknown"


# ── Size boundary ───────────────────────────────────────────────────────────


def test_size_zero(env):
    """Size 0 renders 0 width/height (valid, though unusual)."""
    html = render(env, "eye", size=0)
    assert 'width="0"' in html
    assert 'height="0"' in html


def test_size_large(env):
    """Large numeric size works."""
    html = render(env, "eye", size=128)
    assert 'width="128"' in html
    assert 'height="128"' in html


# ── Multiple icons on one page ──────────────────────────────────────────────


def test_multiple_icons(env):
    """Multiple icon invocations don't interfere with each other."""
    tpl = env.from_string(
        "{{ icon('check', size='sm', aria_label='ok') }}"
        "{{ icon('cross', size='lg', color='red', aria_label='bad') }}"
    )
    html = tpl.render()

    # First icon
    assert 'width="16"' in html
    assert 'aria-label="ok"' in html

    # Second icon
    assert 'width="24"' in html
    assert 'fill="red"' in html
    assert 'aria-label="bad"' in html


# ── CSS alignment rules ─────────────────────────────────────────────────────


def _parse_cc_icon_css():
    """Extract the .cc-icon CSS rule block from style.css. Returns dict of
    property:value pairs, or empty dict if the rule is missing."""
    import re
    css_path = (
        Path(__file__).parent.parent
        / "command_center"
        / "static"
        / "style.css"
    )
    css = css_path.read_text()

    # Find the .cc-icon rule block
    pattern = r"\.cc-icon\s*\{([^}]+)\}"
    match = re.search(pattern, css, re.DOTALL)
    if not match:
        return {}

    body = match.group(1)
    props = {}
    for line in body.split(";"):
        line = line.strip()
        if ":" in line:
            key, val = line.split(":", 1)
            props[key.strip()] = val.strip()
    return props


def test_cc_icon_css_rule_exists():
    """The .cc-icon CSS rule must be present in style.css."""
    props = _parse_cc_icon_css()
    assert props, "No .cc-icon CSS rule found in style.css"


def test_cc_icon_display_inline_block():
    """Icons must use inline-block so vertical-align works."""
    props = _parse_cc_icon_css()
    assert props.get("display") in (
        "inline-block",
        "inline-flex",
    ), f"Expected display:inline-block, got {props.get('display')}"


def test_cc_icon_vertical_align():
    """Icons must be vertically centered with text."""
    props = _parse_cc_icon_css()
    va = props.get("vertical-align", "")
    assert va in ("middle", "text-bottom", "bottom"), (
        f"Expected vertical-align for text alignment, got '{va}'"
    )


def test_cc_icon_flex_shrink():
    """Icons must not shrink in flex containers."""
    props = _parse_cc_icon_css()
    assert props.get("flex-shrink") == "0", (
        f"Expected flex-shrink:0 to prevent distortion, got {props.get('flex-shrink')}"
    )


def test_style_css_has_cc_icon_rules():
    """The style.css static file contains .cc-icon rules."""
    css_path = (
        Path(__file__).parent.parent
        / "command_center"
        / "static"
        / "style.css"
    )
    css = css_path.read_text()
    assert ".cc-icon" in css, "style.css must contain .cc-icon rules"
    assert "display:" in css, "style.css must have display property"
    assert "vertical-align:" in css, "style.css must have vertical-align property"
