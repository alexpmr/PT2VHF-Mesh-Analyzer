"""Assinatura Windows pela SignPath Foundation no CI.

Os passos só rodam com os segredos SIGNPATH_API_TOKEN e SIGNPATH_ORGANIZATION_ID; sem eles o
build segue sem assinatura, como antes. Com eles, nada sai sem assinatura válida.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = (ROOT / ".github/workflows/windows.yml").read_text(encoding="utf-8")
ACTION = "signpath/github-action-submit-signing-request@v2"
GUARD = "if: ${{ env.SIGNPATH_ENABLED == 'true' }}"


def windows_job():
    start = WORKFLOW.index("  package-win10-win11:")
    end = WORKFLOW.index("\n  package-linux:")
    return WORKFLOW[start:end]


def steps(job):
    """Divide o job em passos (texto de cada '- name:' ou '- uses:' até o próximo)."""
    parts = re.split(r"\n(?=      - (?:name|uses): )", job)
    return parts[1:]


def index_of(items, needle):
    for i, step in enumerate(items):
        if needle in step:
            return i
    raise AssertionError("passo não encontrado: " + needle)


class SignPathWorkflowTest(unittest.TestCase):
    def setUp(self):
        self.job = windows_job()
        self.steps = steps(self.job)

    def test_enabled_only_with_both_secrets_and_never_on_pull_requests(self):
        line = next(l for l in self.job.splitlines() if "SIGNPATH_ENABLED:" in l)
        self.assertIn("secrets.SIGNPATH_API_TOKEN != ''", line)
        self.assertIn("secrets.SIGNPATH_ORGANIZATION_ID != ''", line)
        self.assertIn("github.event_name != 'pull_request'", line)

    def test_every_signpath_step_is_guarded(self):
        signing = [s for s in self.steps if ACTION in s or "unsigned" in s or "Get-AuthenticodeSignature" in s]
        self.assertGreaterEqual(len(signing), 6)
        for step in signing:
            self.assertIn(GUARD, step, step.splitlines()[0])

    def test_skip_is_logged_without_failing(self):
        skip = self.steps[index_of(self.steps, "Assinatura SignPath desativada")]
        self.assertIn("if: ${{ env.SIGNPATH_ENABLED != 'true' }}", skip)
        self.assertNotIn("exit 1", skip)
        self.assertNotIn("throw", skip)

    def test_exe_is_signed_before_tests_copies_and_installer(self):
        self.assertEqual(self.job.count(ACTION), 2)
        sign_exe = index_of(self.steps, "Assinar EXE com SignPath")
        self.assertIn(ACTION, self.steps[sign_exe])
        self.assertLess(index_of(self.steps, "Compilar EXE Windows 10/11 x64"), sign_exe)
        self.assertLess(sign_exe, index_of(self.steps, "Testar HTTPS do EXE empacotado"))
        self.assertLess(sign_exe, index_of(self.steps, "Criar ZIP portable e hash"))
        self.assertLess(sign_exe, index_of(self.steps, "Compilar instalador"))

    def test_setup_is_signed_before_upload_and_hashes_are_recomputed(self):
        sign_setup = index_of(self.steps, "Assinar instalador com SignPath")
        self.assertLess(index_of(self.steps, "Compilar instalador"), sign_setup)
        self.assertLess(sign_setup, index_of(self.steps, "actions/upload-artifact@v4\n        with:\n          name: PT2VHF-Mesh-Analyzer-Windows10-Windows11"))
        apply = self.steps[index_of(self.steps, "Aplicar instalador assinado")]
        self.assertIn("SHA256SUMS.txt", apply)
        for name in ("Setup-Win10-Win11-x64.exe", "Setup-Win11-x64.exe"):
            self.assertIn(name, apply)

    def test_signed_files_must_be_valid(self):
        checks = [s for s in self.steps if "Get-AuthenticodeSignature" in s]
        self.assertEqual(len(checks), 2)
        for step in checks:
            self.assertIn("'Valid'", step)
            self.assertIn("throw", step)

    def test_signpath_inputs(self):
        for step in (s for s in self.steps if ACTION in s):
            self.assertIn("api-token: ${{ secrets.SIGNPATH_API_TOKEN }}", step)
            self.assertIn("organization-id: ${{ secrets.SIGNPATH_ORGANIZATION_ID }}", step)
            self.assertIn("github-artifact-id: ${{ steps.", step)
            self.assertIn("wait-for-completion: true", step)
            self.assertIn("output-artifact-directory:", step)


class SigningDocsTest(unittest.TestCase):
    def test_code_signing_policy(self):
        text = (ROOT / "CODE_SIGNING_POLICY.md").read_text(encoding="utf-8")
        self.assertIn("Free code signing provided by SignPath.io, certificate by SignPath Foundation", text)
        self.assertIn("GitHub Actions", text)

    def test_osi_license_gpl3(self):
        text = (ROOT / "LICENSE").read_text(encoding="utf-8")
        self.assertIn("GNU GENERAL PUBLIC LICENSE", text)
        self.assertIn("Version 3, 29 June 2007", text)
        self.assertIn("GPL-3.0", (ROOT / "docs/SIGNPATH_APPLICATION.md").read_text(encoding="utf-8"))
        self.assertNotIn("Pending", (ROOT / "docs/SIGNPATH_APPLICATION.md").read_text(encoding="utf-8"))

    def test_privacy_discloses_every_network_use(self):
        text = (ROOT / "PRIVACY.md").read_text(encoding="utf-8")
        for host in ("www.pt2vhf.com", "download.php", "api.open-meteo.com", "api.rainviewer.com",
                     "tile.openstreetmap.org", "api.telegram.org", "api.github.com"):
            self.assertIn(host, text)


if __name__ == "__main__":
    unittest.main()
