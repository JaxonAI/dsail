"""`dsail init` writes every artifact, idempotently, and preserves what is there;
`dsail codex-plugin` builds the plugin bundle from the same pieces."""

import json
import os
import tempfile
import unittest

from dsail import contract, scaffold
from dsail._version import __version__


def _frontmatter(text):
    """A skill file's frontmatter as a strict YAML reader sees it, for the
    flat ``key: value`` lines the scaffold writes: a double-quoted value is a
    JSON string, and a plain value may not carry ``: `` or `` #``."""
    head, sep, _ = text[len("---\n"):].partition("\n---\n")
    if not text.startswith("---\n") or not sep:
        raise AssertionError("no frontmatter")
    fields = {}
    for line in head.splitlines():
        key, value = line.split(": ", 1)
        if value.startswith('"'):
            value = json.loads(value)
        elif ": " in value or " #" in value:
            raise AssertionError("plain value a YAML reader rejects: %r" % line[:80])
        fields[key] = value
    return fields


ALL_FILES = {
    scaffold.SKILL_RELATIVE,
    scaffold.CODEX_SKILL_RELATIVE,
    ".mcp.json",
    scaffold.CODEX_CONFIG,
    "CLAUDE.md",
    "AGENTS.md",
}

# The package root: this test file is <root>/test/test_scaffold.py. The public
# repository's root carries the plugin bundle, and it is the same tree.
PACKAGE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CLAUDE_DIR = os.path.join("plugins", "dsail")
CODEX_DIR = os.path.join("codex-plugins", "dsail")

BUNDLE_FILES = (
    scaffold.CLAUDE_MARKETPLACE_RELATIVE,
    scaffold.PLUGIN_MARKETPLACE_RELATIVE,
    os.path.join(CLAUDE_DIR, scaffold.CLAUDE_PLUGIN_MANIFEST_RELATIVE),
    os.path.join(CODEX_DIR, scaffold.PLUGIN_MANIFEST_RELATIVE),
    os.path.join(CODEX_DIR, scaffold.CODEX_PLUGIN_MCP_JSON),
) + tuple(
    os.path.join(plugin_dir, relative)
    for plugin_dir in (CLAUDE_DIR, CODEX_DIR)
    for relative in (
        ("README.md", os.path.join("skills", "dsail", "SKILL.md"))
        + tuple(
            os.path.join("skills", skill["name"], "SKILL.md")
            for skill in contract.phrasing()["directory_listing"]["domain_skills"]
        )
    )
)


def codex_entry_path(marketplace):
    """The plugin directory the Codex marketplace's one entry points at."""
    (entry,) = marketplace["plugins"]
    return entry["source"]["path"]


class InitTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="dsail-init-")

    def _read(self, relative):
        with open(os.path.join(self.root, relative), "r", encoding="utf-8") as handle:
            return handle.read()

    def _write(self, relative, text):
        path = os.path.join(self.root, relative)
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)

    def test_fresh_repo_gets_both_skills_both_mcp_configs_and_both_stanzas(self):
        outcomes = scaffold.init(self.root)
        self.assertEqual(set(outcomes.values()), {"created"})
        self.assertEqual(set(outcomes), ALL_FILES)

        skill = self._read(scaffold.SKILL_RELATIVE)
        authoring = contract.authoring()
        self.assertTrue(skill.startswith("---\nname: dsail\n"))
        self.assertIn(authoring["authoring_sequence"].strip().splitlines()[0], skill)
        self.assertIn(authoring["grammar_guide"].strip().splitlines()[0], skill)
        self.assertIn(authoring["integrity_rule"].strip(), skill)
        self.assertIn("dsail serve", skill)
        # The Codex skill is the same bytes at the path Codex reads.
        self.assertEqual(skill, self._read(scaffold.CODEX_SKILL_RELATIVE))

        mcp = json.loads(self._read(".mcp.json"))
        self.assertEqual(mcp["mcpServers"]["dsail"], {"command": "dsail", "args": ["mcp"]})

        toml = self._read(scaffold.CODEX_CONFIG)
        self.assertIn(scaffold.TOML_START, toml)
        self.assertIn("[mcp_servers.dsail]", toml)
        self.assertIn('command = "dsail"', toml)
        self.assertIn('args = ["mcp"]', toml)
        self.assertNotIn("env =", toml)

        for name in ("CLAUDE.md", "AGENTS.md"):
            stanza = self._read(name)
            self.assertIn(scaffold.START, stanza)
            self.assertIn(scaffold.END, stanza)
            self.assertIn(".agents/skills/dsail/SKILL.md", stanza)
            self.assertIn(".claude/skills/dsail/SKILL.md", stanza)

    def test_the_stanza_and_skill_carry_the_no_mcp_path_explicitly(self):
        """A Codex cloud task has no MCP layer and no tool list to notice DSAIL in;
        the repo text is its whole discovery, so it must say: use the CLI or the
        client, unprompted."""
        for text in (scaffold.stanza(), scaffold.skill_markdown()):
            self.assertIn("no MCP layer", text)
            self.assertIn("dsail.Client", text)
            self.assertIn("pip install dsail", text)
        self.assertIn("without asking", scaffold.stanza())
        self.assertIn("Codex cloud", scaffold.stanza())

    def test_rerun_is_unchanged_everywhere(self):
        scaffold.init(self.root)
        outcomes = scaffold.init(self.root)
        self.assertEqual(set(outcomes.values()), {"unchanged"})

    def test_existing_mcp_json_entries_are_preserved(self):
        self._write(".mcp.json", json.dumps({"mcpServers": {"other": {"command": "x"}}, "extra": 1}))
        scaffold.init(self.root, url="https://dsail.example")
        mcp = json.loads(self._read(".mcp.json"))
        self.assertEqual(mcp["mcpServers"]["other"], {"command": "x"})
        self.assertEqual(mcp["extra"], 1)
        self.assertEqual(mcp["mcpServers"]["dsail"]["env"], {"DSAIL_URL": "https://dsail.example"})
        toml = self._read(scaffold.CODEX_CONFIG)
        self.assertIn('env = { DSAIL_URL = "https://dsail.example" }', toml)

    def test_existing_codex_config_keeps_its_tables_and_gets_one_block(self):
        original = 'model = "gpt-5"\n\n[mcp_servers.other]\ncommand = "x"\n'
        self._write(scaffold.CODEX_CONFIG, original)
        scaffold.init(self.root)
        first = self._read(scaffold.CODEX_CONFIG)
        self.assertTrue(first.startswith(original))
        self.assertEqual(first.count("[mcp_servers.dsail]"), 1)
        self.assertEqual(first.count(scaffold.TOML_START), 1)

        edited = first.replace('args = ["mcp"]', 'args = ["OLD"]') + "\n[profiles.x]\ny = 1\n"
        self._write(scaffold.CODEX_CONFIG, edited)
        outcomes = scaffold.init(self.root)
        self.assertEqual(outcomes[scaffold.CODEX_CONFIG], "updated")
        final = self._read(scaffold.CODEX_CONFIG)
        self.assertNotIn("OLD", final)
        self.assertEqual(final.count("[mcp_servers.dsail]"), 1)
        self.assertTrue(final.startswith(original))
        self.assertIn("[profiles.x]\ny = 1", final)

    def test_existing_claude_md_keeps_its_content_and_gets_one_stanza(self):
        original = "# My project\n\nDo the thing.\n"
        self._write("CLAUDE.md", original)
        scaffold.init(self.root)
        first = self._read("CLAUDE.md")
        self.assertTrue(first.startswith(original))
        self.assertEqual(first.count(scaffold.START), 1)

        # A later package with different stanza text replaces the block in place.
        edited = first.replace("policy verification", "OLD TEXT")
        self._write("CLAUDE.md", edited + "\n## Afterwards\nkept\n")
        outcomes = scaffold.init(self.root)
        self.assertEqual(outcomes["CLAUDE.md"], "updated")
        final = self._read("CLAUDE.md")
        self.assertNotIn("OLD TEXT", final)
        self.assertEqual(final.count(scaffold.START), 1)
        self.assertTrue(final.startswith(original))
        self.assertIn("## Afterwards\nkept", final)

    def test_flags_limit_what_is_written(self):
        outcomes = scaffold.init(self.root, write_skill=False, write_mcp=False, stanza_files=("AGENTS.md",))
        self.assertEqual(set(outcomes), {"AGENTS.md"})
        outcomes = scaffold.init(self.root, write_codex=False, stanza_files=())
        self.assertEqual(set(outcomes), {scaffold.SKILL_RELATIVE, ".mcp.json"})


class CodexPluginTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="dsail-plugin-")

    def _json(self, relative):
        with open(os.path.join(self.root, relative), "r", encoding="utf-8") as handle:
            return json.load(handle)

    def _text(self, relative):
        with open(os.path.join(self.root, relative), "r", encoding="utf-8") as handle:
            return handle.read()

    def test_the_bundle_has_the_marketplace_layout_and_the_plugin_skill_is_the_init_skill_relisted(self):
        outcomes = scaffold.codex_plugin(self.root)
        self.assertEqual(set(outcomes.values()), {"created"})
        marketplace = self._json(scaffold.PLUGIN_MARKETPLACE_RELATIVE)
        self.assertEqual(marketplace["name"], scaffold.MARKETPLACE_NAME)
        entry = marketplace["plugins"][0]
        self.assertEqual(entry["name"], "dsail")
        self.assertEqual(entry["source"], {"source": "local", "path": "./codex-plugins/dsail"})
        self.assertIn(entry["policy"]["installation"], ("AVAILABLE", "INSTALLED_BY_DEFAULT"))

        manifest = self._json(os.path.join(CODEX_DIR, scaffold.PLUGIN_MANIFEST_RELATIVE))
        self.assertEqual(manifest["name"], "dsail")
        self.assertEqual(manifest["version"], __version__)
        self.assertEqual(manifest["skills"], "./skills/")
        self.assertEqual(manifest["mcpServers"], "./codex.mcp.json")
        self.assertNotIn("apps", manifest, "no connector without an app id")
        self.assertEqual(manifest["description"], contract.phrasing()["lead"])
        self.assertEqual(manifest["interface"]["displayName"], "DSAIL")
        self.assertTrue(manifest["interface"]["websiteURL"].startswith(contract.docs_url()))

        mcp = self._json(os.path.join(CODEX_DIR, "codex.mcp.json"))
        self.assertEqual(mcp, {"mcpServers": {"dsail": {"command": "dsail", "args": ["mcp"]}}})
        self.assertFalse(os.path.exists(os.path.join(self.root, CODEX_DIR, ".app.json")))
        for name in (".mcp.json", "mcp.json"):
            self.assertFalse(os.path.exists(os.path.join(self.root, CODEX_DIR, name)))

        # The plugin's main skill is the `dsail init` skill with three changes:
        # the directory listing's description, review guidance for a client
        # connected to the hosted server, and what to tell a person in a chat
        # app who added the plugin but never connected its connector.
        listing = contract.phrasing()["directory_listing"]
        plugin_skill = self._text(os.path.join(CODEX_DIR, "skills", "dsail", "SKILL.md"))
        self.assertEqual(plugin_skill, scaffold.plugin_skill_markdown())
        self.assertEqual(_frontmatter(plugin_skill), {"name": "dsail", "description": listing["skill_description"]})
        self.assertIn("`dsail_review` once", plugin_skill)
        self.assertIn("choose Connect next to DSAIL and sign in", plugin_skill)
        connect_at = plugin_skill.index("- In a chat app, where there is no terminal")
        self.assertLess(connect_at, plugin_skill.index("- No `dsail_*` tools in this session"),
                        "the chat app's path comes before the CLI fallback, which is for coding environments")
        init_skill = scaffold.skill_markdown()
        self.assertNotIn("In a chat app", init_skill, "`dsail init` writes into a repository, not a chat app")
        tail = init_skill.split("- Integration code fetches the prompt pack", 1)[1]
        self.assertTrue(plugin_skill.endswith(tail), "only the description and the review bullet differ")
        for skill in listing["domain_skills"]:
            with self.subTest(skill=skill["name"]):
                text = self._text(os.path.join(CODEX_DIR, "skills", skill["name"], "SKILL.md"))
                self.assertEqual(text, scaffold.domain_skill_markdown(skill))
                self.assertEqual(_frontmatter(text), skill)
        readme = self._text(os.path.join(CODEX_DIR, "README.md"))
        self.assertIn(contract.phrasing()["lead"], readme)
        self.assertIn(listing["description"], readme)
        self.assertIn(contract.docs_url(), readme)
        self.assertIn("> " + scaffold.STARTER_PROMPT + "\n", readme)

    def test_the_starter_prompt_runs_without_attachments(self):
        """The directory starter carries its policy and case inline, is not a
        slash command, and says the policy is confirmed so the first reply
        compiles instead of asking (TJP-937)."""
        starter = scaffold.STARTER_PROMPT
        self.assertFalse(starter.startswith("/"))
        self.assertIn("confirmed", starter)
        for fact in ("$60 per person", "over $25", "alcohol not reimbursable", "$140", "for two"):
            with self.subTest(fact=fact):
                self.assertIn(fact, starter)

    def test_the_init_skill_is_unchanged_by_the_directory_listing(self):
        """`dsail init` registers the stdio proxy, so its skill keeps the lead
        and sends every review to `dsail_open_review`."""
        skill = scaffold.skill_markdown()
        self.assertEqual(_frontmatter(skill), {"name": "dsail", "description": scaffold.skill_description()})
        self.assertNotIn(contract.phrasing()["directory_listing"]["skill_description"], skill)
        self.assertNotIn("`dsail_review` once", skill)
        self.assertIn("call the `dsail_open_review` MCP tool", skill)

    def test_an_app_id_bundles_the_connector_and_its_absence_removes_it(self):
        scaffold.codex_plugin(self.root, app_id="asdk_app_0123")
        manifest = self._json(os.path.join(CODEX_DIR, scaffold.PLUGIN_MANIFEST_RELATIVE))
        self.assertEqual(manifest["apps"], "./.app.json")
        app = self._json(os.path.join(CODEX_DIR, ".app.json"))
        self.assertEqual(app, {"apps": {"dsail": {"id": "asdk_app_0123", "required": False}}})

        outcomes = scaffold.codex_plugin(self.root)
        self.assertEqual(outcomes[os.path.join(CODEX_DIR, ".app.json")], "removed")
        self.assertNotIn("apps", self._json(os.path.join(CODEX_DIR, scaffold.PLUGIN_MANIFEST_RELATIVE)))

    def test_the_codex_plugin_has_a_directory_of_its_own(self):
        """The stdio proxy sits outside the directory Anthropic scans: nothing
        the Codex plugin writes lands under `plugins/`."""
        outcomes = scaffold.codex_plugin(self.root)
        self.assertNotIn("plugins", os.listdir(self.root))
        for relative in outcomes:
            with self.subTest(file=relative):
                self.assertFalse(relative.startswith("plugins" + os.sep), relative)

    def test_a_pinned_url_reaches_the_bundled_server_entry(self):
        scaffold.codex_plugin(self.root, url="https://dsail.example")
        mcp = self._json(os.path.join(CODEX_DIR, "codex.mcp.json"))
        self.assertEqual(mcp["mcpServers"]["dsail"]["env"], {"DSAIL_URL": "https://dsail.example"})

    def test_rebuild_is_unchanged(self):
        scaffold.codex_plugin(self.root, app_id="asdk_app_0123")
        outcomes = scaffold.codex_plugin(self.root, app_id="asdk_app_0123")
        self.assertEqual(set(outcomes.values()), {"unchanged"})


class PluginBundleTests(unittest.TestCase):
    """One plugin directory, two marketplaces — and the committed copy is generated."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="dsail-bundle-")

    def _json(self, root, relative):
        with open(os.path.join(root, relative), "r", encoding="utf-8") as handle:
            return json.load(handle)

    def _text(self, root, relative):
        with open(os.path.join(root, relative), "r", encoding="utf-8") as handle:
            return handle.read()

    def test_the_bundle_carries_both_marketplaces_over_one_plugin(self):
        outcomes = scaffold.plugin_bundle(self.root)
        self.assertEqual(set(outcomes), set(BUNDLE_FILES))
        self.assertEqual(set(outcomes.values()), {"created"})
        lead = contract.phrasing()["lead"]
        listing = contract.phrasing()["directory_listing"]
        hosted = {"dsail": {"type": "http", "url": contract.phrasing()["api_url"].rstrip("/") + "/mcp"}}

        marketplace = self._json(self.root, scaffold.CLAUDE_MARKETPLACE_RELATIVE)
        self.assertEqual(marketplace["name"], scaffold.MARKETPLACE_NAME)
        self.assertEqual(marketplace["owner"]["name"], "Jaxon, Inc.")
        self.assertEqual(marketplace["metadata"], {"pluginRoot": "./plugins"})
        self.assertEqual(marketplace["description"], lead)
        (entry,) = marketplace["plugins"]
        self.assertEqual(entry["name"], "dsail")
        self.assertEqual(entry["source"], "./plugins/dsail")
        self.assertEqual(entry["displayName"], listing["display_name"])
        self.assertEqual(entry["description"], listing["description"])
        self.assertEqual(entry["version"], __version__)
        self.assertEqual(entry["homepage"], contract.docs_url())
        self.assertEqual(entry["repository"], scaffold.PUBLIC_REPOSITORY)
        for tag in entry["tags"]:
            self.assertIn(tag, contract.phrasing()["trigger_phrases"].values())

        # The Claude manifest is the directory listing, and names the hosted
        # server: claude.ai ignores a plugin's local servers, and no file a
        # Claude client reads declares the stdio proxy.
        manifest = self._json(self.root, os.path.join(CLAUDE_DIR, scaffold.CLAUDE_PLUGIN_MANIFEST_RELATIVE))
        self.assertEqual(manifest["name"], "dsail")
        self.assertEqual(manifest["displayName"], listing["display_name"])
        self.assertEqual(manifest["version"], __version__)
        self.assertEqual(manifest["description"], listing["description"])
        self.assertEqual(manifest["skills"], "./skills/")
        self.assertEqual(manifest["mcpServers"], hosted)
        # The links Anthropic's directory shows on the listing: the product page
        # as the homepage, and documentation, support and legal pages on the docs site.
        docs = contract.docs_url()
        self.assertEqual(manifest["homepage"], scaffold.PRODUCT_URL)
        self.assertEqual(manifest["documentationUrl"], docs)
        self.assertEqual(manifest["supportUrl"], docs + "/support.md")
        self.assertEqual(manifest["privacyPolicyUrl"], docs + "/legal/privacy.md")
        self.assertEqual(manifest["termsOfServiceUrl"], docs + "/legal/terms.md")

        # The Codex half keeps the lead and the stdio proxy, in a directory of
        # its own: Anthropic's directory scans the Claude plugin's directory.
        self.assertEqual(codex_entry_path(self._json(self.root, scaffold.PLUGIN_MARKETPLACE_RELATIVE)),
                         "./codex-plugins/dsail")
        codex = self._json(self.root, os.path.join(CODEX_DIR, scaffold.PLUGIN_MANIFEST_RELATIVE))
        self.assertEqual(codex["version"], __version__)
        self.assertEqual(codex["description"], lead)
        self.assertEqual(codex["mcpServers"], "./codex.mcp.json")
        self.assertEqual(self._json(self.root, os.path.join(CODEX_DIR, "codex.mcp.json")),
                         {"mcpServers": {"dsail": {"command": "dsail", "args": ["mcp"]}}})
        for relative in scaffold.CLAUDE_PLUGIN_FORBIDDEN:
            with self.subTest(file=relative):
                self.assertFalse(os.path.exists(os.path.join(self.root, CLAUDE_DIR, relative)))

        # One name, "DSAIL", on every listing; `dsail` in every manifest.
        self.assertEqual(manifest["displayName"], "DSAIL")
        self.assertEqual(entry["displayName"], "DSAIL")
        self.assertEqual(codex["interface"]["displayName"], "DSAIL")
        codex_entry = self._json(self.root, scaffold.PLUGIN_MARKETPLACE_RELATIVE)["plugins"][0]
        for name in (manifest["name"], entry["name"], codex["name"], codex_entry["name"]):
            self.assertEqual(name, "dsail")
        readme = self._text(self.root, os.path.join(CLAUDE_DIR, "README.md"))
        self.assertNotIn(self.root, readme, "the README must not carry a build machine's path")

        # Each manifest's keywords name its own ecosystem only.
        self.assertNotIn("codex", manifest["keywords"])
        self.assertNotIn("codex", entry["keywords"])
        self.assertNotIn("claude-code", codex["keywords"])

    def test_what_both_marketplaces_show_names_neither_client(self):
        """Both marketplaces list a plugin directory with the same README and
        skills (claude.ai's Contents tab renders them), so the shared text
        describes kinds of client and names neither ecosystem's."""
        scaffold.plugin_bundle(self.root)
        shared = [relative for relative in BUNDLE_FILES if relative.endswith(("README.md", "SKILL.md"))]
        for relative in shared:
            with self.subTest(file=relative):
                text = self._text(self.root, relative).lower()
                for client in ("codex", "claude", "chatgpt", "cowork"):
                    self.assertNotIn(client, text)

    def test_a_pinned_url_reaches_the_claude_manifests_hosted_server(self):
        scaffold.plugin_bundle(self.root, url="https://staging.example/")
        manifest = self._json(self.root, os.path.join(CLAUDE_DIR, scaffold.CLAUDE_PLUGIN_MANIFEST_RELATIVE))
        self.assertEqual(manifest["mcpServers"], {"dsail": {"type": "http", "url": "https://staging.example/mcp"}})

    def test_the_two_plugins_carry_the_same_skills_and_readme(self):
        scaffold.plugin_bundle(self.root)
        for relative in BUNDLE_FILES:
            if relative.startswith(CLAUDE_DIR + os.sep) and relative.endswith(("README.md", "SKILL.md")):
                with self.subTest(file=relative):
                    codex_relative = CODEX_DIR + relative[len(CLAUDE_DIR):]
                    self.assertEqual(self._text(self.root, relative), self._text(self.root, codex_relative))

    def test_a_rebuild_removes_the_codex_files_an_older_bundle_left_in_the_claude_plugin(self):
        """An older bundle kept the stdio proxy, the Codex manifest and the
        connector beside the Claude manifest; Anthropic's directory refuses the
        version while any of them is there."""
        plugin_dir = os.path.join(self.root, CLAUDE_DIR)
        stale = json.dumps({"mcpServers": {"dsail": {"command": "dsail", "args": ["mcp"]}}})
        for relative in scaffold.CLAUDE_PLUGIN_FORBIDDEN:
            path = os.path.join(plugin_dir, relative)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(stale)
        outcomes = scaffold.plugin_bundle(self.root)
        for relative in scaffold.CLAUDE_PLUGIN_FORBIDDEN:
            with self.subTest(file=relative):
                self.assertEqual(outcomes[os.path.join(CLAUDE_DIR, relative)], "removed")
                self.assertFalse(os.path.exists(os.path.join(plugin_dir, relative)))
        self.assertFalse(os.path.exists(os.path.join(plugin_dir, ".codex-plugin")))
        self.assertEqual(self._json(self.root, os.path.join(CODEX_DIR, "codex.mcp.json")),
                         {"mcpServers": {"dsail": {"command": "dsail", "args": ["mcp"]}}})
        self.assertNotIn(os.path.join(CLAUDE_DIR, ".mcp.json"), scaffold.plugin_bundle(self.root))

    def test_the_committed_bundle_is_what_the_package_generates(self):
        """The public repository's root IS the bundle; it must be regenerated with the version.

        `dsail plugin-bundle sdk/dsail` refreshes it. Skipped when the bundle is
        not beside this test (an installed wheel), never when it is stale.
        """
        committed = os.path.join(PACKAGE_ROOT, scaffold.CLAUDE_MARKETPLACE_RELATIVE)
        if not os.path.exists(committed):
            self.skipTest("no committed bundle beside this test")
        scaffold.plugin_bundle(self.root)
        for relative in BUNDLE_FILES:
            with self.subTest(file=relative):
                self.assertEqual(
                    self._text(self.root, relative), self._text(PACKAGE_ROOT, relative),
                    "%s is stale: run `dsail plugin-bundle sdk/dsail` and commit" % relative,
                )

    def test_the_committed_claude_plugin_holds_only_what_the_directory_accepts(self):
        """The byte-equality check walks BUNDLE_FILES only; any other file in
        the directory Anthropic scans could still fail it. Its directory takes
        Markdown, text, JSON, YAML and images, and reads a `*.mcp.json` as a
        local server it refuses from an organization that is not Verified."""
        plugin_dir = os.path.join(PACKAGE_ROOT, CLAUDE_DIR)
        if not os.path.isdir(plugin_dir):
            self.skipTest("no committed bundle beside this test")
        expected = {
            os.path.relpath(relative, CLAUDE_DIR) for relative in BUNDLE_FILES
            if relative.startswith(CLAUDE_DIR + os.sep)
        }
        found = set()
        for folder, _, names in os.walk(plugin_dir):
            for name in names:
                found.add(os.path.relpath(os.path.join(folder, name), plugin_dir))
        self.assertEqual(found, expected)
        for relative in found:
            with self.subTest(file=relative):
                self.assertTrue(relative.endswith((".md", ".json")), relative)
                self.assertFalse(relative.endswith(".mcp.json"), relative)

    def test_rebuild_is_unchanged(self):
        scaffold.plugin_bundle(self.root)
        self.assertEqual(set(scaffold.plugin_bundle(self.root).values()), {"unchanged"})


if __name__ == "__main__":
    unittest.main()
