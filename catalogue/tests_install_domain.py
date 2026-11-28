"""The update (deploy/install.sh) checks the address it is given before it changes anything. On 26 Nov 2026 it was run
with a stray "~" after ripraptor.com, wrote the web server's settings for "ripraptor.com~", and the site served every
visitor a blank page until the file was mended by hand."""

import subprocess
import sys
import tempfile
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

INSTALL = Path(settings.BASE_DIR) / "deploy" / "install.sh"


def run_check(address, *others):
    """Run the script's lines up to the check (REPO= comes straight after it), which change nothing, with ``address``
    and any other domains."""
    text = INSTALL.read_text()
    head = text[:text.index("\nREPO=")]
    return subprocess.run(["bash", "-c", head + "\necho \"$DOMAIN\"", "install.sh", address, *others],
                          capture_output=True, text=True, timeout=10)


def caddyfile(address, *others):
    """The web server's settings the script writes for ``address`` and the other domains, written to a temporary
    file instead of /etc/caddy."""
    text = INSTALL.read_text()
    head = text[:text.index("\nREPO=")]
    start = text.index("FORWARDED=")
    block = text[start:text.index("\nCADDY\n", start) + len("\nCADDY\n")]
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder) / "Caddyfile"
        script = head + "\n" + block.replace("/etc/caddy/Caddyfile", str(out))
        done = subprocess.run(["bash", "-c", script, "install.sh", address, *others],
                              capture_output=True, text=True, timeout=10)
        assert done.returncode == 0, done.stderr
        return out.read_text()


class AddressCheckTests(SimpleTestCase):
    def test_the_check_comes_before_anything_is_installed(self):
        text = INSTALL.read_text()
        self.assertLess(text.index("WEB_ADDRESS"), text.index("apt-get"))
        self.assertLess(text.index("WEB_ADDRESS"), text.index("Caddyfile"))

    def test_a_web_address_goes_through(self):
        for address, kept in (("ripraptor.com", "ripraptor.com"), ("RipRaptor.com", "ripraptor.com"),
                              ("shop.example.co.uk", "shop.example.co.uk"), ("my-site.com", "my-site.com")):
            with self.subTest(address=address):
                done = run_check(address)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(done.stdout.strip(), kept)

    def test_anything_else_stops_before_a_change(self):
        for address in ("ripraptor.com~", "ripraptor.com ", " ripraptor.com", "ripraptor", "https://ripraptor.com",
                        "ripraptor.com/", "ripraptor..com", ".ripraptor.com", "ripraptor.com.", "-ripraptor.com",
                        "ripraptor.com;rm", ""):
            with self.subTest(address=address):
                done = run_check(address)
                self.assertNotEqual(done.returncode, 0)
                self.assertEqual(done.stdout, "")
        self.assertIn('"ripraptor.com~" is not a web address', run_check("ripraptor.com~").stderr)


class OtherDomainTests(SimpleTestCase):
    """Until 28 Nov 2026 only ripraptor.com was named to the web server, so https://ripraptor.co.uk, whose DNS points
    at the same server, had no certificate and every browser showed a connection error."""

    def test_the_site_alone_forwards_only_its_www(self):
        first = caddyfile("ripraptor.com").splitlines()[0]
        self.assertEqual(first, "www.ripraptor.com, http://www.ripraptor.com {")
        self.assertIn("redir https://ripraptor.com{uri} permanent", caddyfile("ripraptor.com"))

    def test_another_domain_and_its_www_forward_to_the_site(self):
        written = caddyfile("ripraptor.com", "RipRaptor.co.uk")
        first = written.splitlines()[0]
        for name in ("www.ripraptor.com", "http://www.ripraptor.com", "ripraptor.co.uk", "www.ripraptor.co.uk",
                     "http://ripraptor.co.uk", "http://www.ripraptor.co.uk"):
            with self.subTest(name=name):
                self.assertIn(name, first.rstrip(" {").split(", "))
        self.assertIn("redir https://ripraptor.com{uri} permanent", written)
        self.assertIn("\nripraptor.com {", written)

    def test_a_bad_other_domain_stops_before_a_change(self):
        for other in ("ripraptor.co.uk~", "www.ripraptor.co.uk", "ripraptor.com", "https://ripraptor.co.uk", "co"):
            with self.subTest(other=other):
                done = run_check("ripraptor.com", other)
                self.assertNotEqual(done.returncode, 0)
                self.assertEqual(done.stdout, "")
        self.assertEqual(run_check("ripraptor.com", "ripraptor.co.uk").returncode, 0)


class ControlSocketTests(SimpleTestCase):
    def test_the_site_starts_without_gunicorns_control_socket(self):
        """gunicorn 25.1 opens a control socket in a folder the site may not write, and logged an error at every start.
        The switch that turns it off came in the same version, so the packages ask for at least that one."""
        service = (Path(settings.BASE_DIR) / "deploy" / "ripraptor.service").read_text()
        start = next(line for line in service.splitlines() if line.startswith("ExecStart="))
        self.assertIn("--no-control-socket", start)
        requirements = (Path(settings.BASE_DIR) / "requirements.txt").read_text()
        self.assertIn("gunicorn>=25.1", requirements)
        done = subprocess.run([sys.executable, "-m", "gunicorn", "--help"], capture_output=True, text=True, timeout=30)
        self.assertIn("--no-control-socket", done.stdout)
