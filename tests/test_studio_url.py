"""Cross-boundary URL policy tests for provider, ledger, and Java parity."""

from __future__ import annotations

import unittest
from pathlib import Path

from studio_aspects.url import LOOPBACK_HOSTS, parse_service_url
from studio_ledger import domain
from studio_providers import ProviderConfig, ProviderConfigError

ROOT = Path(__file__).resolve().parents[1]


class ServiceURLParityTests(unittest.TestCase):
    valid = (
        "http://127.0.0.1:8765/api",
        "http://localhost:8081/api",
        "http://[::1]:8081",
        "HTTP://LOCALHOST:8081/api",
        "https://scores.example.org/v1",
        "https://scores.example.org:443/v1",
    )
    invalid = (
        "ftp://example.com/v1",
        "http://example.com/v1",
        "https://user:pass@example.com/v1",
        "https://@example.com/v1",
        "https://example.com/v1?x=1",
        "https://example.com/v1?",
        "https://example.com/v1#fragment",
        "https://example.com/v1#",
        "https://example.com:0/v1",
        "https://example.com:99999/v1",
        "https://example.com:not-a-port/v1",
        "https://example.com:/v1",
        "http://localhost:8080/a b",
    )

    def test_provider_custom_and_ledger_accept_the_same_common_urls(self) -> None:
        for url in self.valid:
            with self.subTest(url=url):
                self.assertEqual(domain.service_url(url), url)
                self.assertEqual(
                    ProviderConfig(provider="custom", base_url=url).effective_base_url,
                    url.rstrip("/"),
                )

    def test_provider_custom_and_ledger_reject_the_same_common_urls(self) -> None:
        for url in self.invalid:
            with self.subTest(url=url):
                with self.assertRaises(domain.LedgerError):
                    domain.service_url(url)
                with self.assertRaises(ProviderConfigError):
                    ProviderConfig(provider="custom", base_url=url)

    def test_provider_localhost_subdomain_policy_remains_explicit(self) -> None:
        url = "http://foo.localhost:8080/v1"
        self.assertEqual(ProviderConfig(provider="custom", base_url=url).effective_base_url, url)
        with self.assertRaises(ProviderConfigError):
            ProviderConfig(provider="openai", base_url=url)
        with self.assertRaises(domain.LedgerError):
            domain.service_url(url)

    def test_loopback_set_is_shared_and_java_keeps_the_guard_checks(self) -> None:
        self.assertEqual(LOOPBACK_HOSTS, frozenset(domain.LOOPBACK_HOSTS))
        source = (
            ROOT / "services/score-service/src/main/java/org/alphaevolve/studio/scores/domain/PayloadGuard.java"
        ).read_text(encoding="utf-8")
        for fragment in (
            "parsed.getUserInfo() != null",
            "value.indexOf('?') >= 0",
            "value.indexOf('#') >= 0",
            'authority.endsWith(":")',
            "port < 1 || port > 65535",
            "LOOPBACK_HOSTS.contains(host)",
        ):
            with self.subTest(fragment=fragment):
                self.assertIn(fragment, source)

    def test_empty_delimiters_are_not_silently_discarded_by_the_parser(self) -> None:
        for url in ("https://example.com?", "https://example.com#", "https://@example.com"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                parse_service_url(url)


if __name__ == "__main__":
    unittest.main()
