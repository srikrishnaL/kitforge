import pytest

from mcp_keyring import MissingSecrets, expand, parse_env_file, resolve

SECRETS = {"github": "ghp_secret", "a/b": "with slash", "empty": ""}


def lookup(entry):
    return SECRETS.get(entry)


def test_whole_value_reference():
    env, args = resolve({"GITHUB_TOKEN": "keyring:github"}, ["srv"], lookup)
    assert env["GITHUB_TOKEN"] == "ghp_secret"
    assert args == ["srv"]


def test_inline_reference_and_entry_with_slash():
    env, args = resolve({"AUTH": "Bearer ${keyring:github}"},
                        ["--token=${keyring:a/b}", "x${keyring:github}y"], lookup)
    assert env["AUTH"] == "Bearer ghp_secret"
    assert args == ["--token=with slash", "xghp_secrety"]


def test_empty_secret_is_a_value_not_missing():
    env, _ = resolve({"X": "keyring:empty"}, [], lookup)
    assert env["X"] == ""


def test_every_missing_entry_is_reported_once():
    with pytest.raises(MissingSecrets) as e:
        resolve({"A": "keyring:nope", "B": "${keyring:nope2}"}, ["${keyring:nope}"], lookup)
    assert e.value.entries == ["nope", "nope2"]


def test_var_expansion_and_defaults():
    env = {"HOME": "/home/ann", "EMPTY": "", "DIR": "${HOME}/data", "D2": "${UNSET:-fallback}",
           "D3": "${EMPTY:-dflt}", "D4": "${EMPTY}"}
    out, args = resolve(env, ["--root=${DIR}", "${HOME}"], lookup)
    assert out["DIR"] == "/home/ann/data"
    assert out["D2"] == "fallback" and out["D3"] == "dflt" and out["D4"] == ""
    # args see the expanded environment
    assert args == ["--root=/home/ann/data", "/home/ann"]


def test_unknown_variables_and_shell_syntax_are_left_alone():
    env = {"PS1": "${debian_chroot:+($debian_chroot)}\\u@\\h", "X": "${NOT_SET}", "Y": "$HOME",
           "Z": "cost: ${", "W": "keyringish:value"}
    out, _ = resolve(env, [], lookup)
    assert out == env


def test_no_expand_keeps_vars_but_resolves_keyring():
    out, args = resolve({"A": "${HOME}", "HOME": "/h", "T": "keyring:github"}, ["${HOME}"],
                        lookup, expand_env=False)
    assert out["A"] == "${HOME}" and out["T"] == "ghp_secret"
    assert args == ["/h"]


def test_secret_values_are_not_expanded_again():
    # A secret that happens to contain ${...} must reach the server unchanged.
    out, _ = resolve({"P": "keyring:weird"}, [], {"weird": "a${HOME}b"}.get)
    assert out["P"] == "a${HOME}b"
    assert expand("${keyring:weird}", {"HOME": "/h"}, {"weird": "${HOME}"}.get, []) == "${HOME}"


def test_env_file_syntax():
    text = (
        "﻿# comment\n"
        "export GITHUB_TOKEN=keyring:github\n"
        "PLAIN = value with spaces   # trailing comment\n"
        "URL=http://x/#anchor\n"
        "SINGLE='raw $HOME \\n # not a comment'\n"
        'DOUBLE="line1\\nline2 \\"q\\" \\\\"\n'
        'MULTI="first\n'
        'second"\n'
        "EMPTY=\n"
        "\n"
        "   # indented comment\n"
    )
    assert parse_env_file(text) == {
        "GITHUB_TOKEN": "keyring:github",
        "PLAIN": "value with spaces",
        "URL": "http://x/#anchor",
        "SINGLE": "raw $HOME \\n # not a comment",
        "DOUBLE": 'line1\nline2 "q" \\',
        "MULTI": "first\nsecond",
        "EMPTY": "",
    }


@pytest.mark.parametrize("bad", ["just words", 'A="unterminated', "B='open"])
def test_env_file_errors(bad):
    with pytest.raises(ValueError):
        parse_env_file(bad)
