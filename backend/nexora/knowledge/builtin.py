"""Mitgelieferte Vorlagen (Stand 1.2.0). Sie werden einmalig durch die Migration 0014
angelegt und sind danach ganz normal bearbeitbar. Diese Liste nie nachträglich ändern:
Neue Vorlagen späterer Versionen bekommen eine eigene Liste und eine eigene Migration.
"""

from __future__ import annotations

from typing import Any

BEMERKUNGEN: dict[str, Any] = {"key": "bemerkungen", "label": "Bemerkungen", "type": "markdown"}


def _f(key: str, label: str, kind: str, **extra: Any) -> dict[str, Any]:
    return {"key": key, "label": label, "type": kind, **extra}


BUILTIN_TEMPLATES_V1: list[dict[str, Any]] = [
    {
        "key": "hinweis",
        "name": "Wichtige Hinweise",
        "icon": "alert",
        "description": "Freier Hinweis, z. B. für die erste Seite. Mit „Wichtig“ angeheftet "
        "erscheint er in der Übersicht.",
        "fields": [_f("inhalt", "Inhalt", "markdown", required=True)],
    },
    {
        "key": "internet",
        "name": "Internetzugang",
        "icon": "globe",
        "description": "Anschluss, Tarif, feste IP-Adressen und Portweiterleitungen.",
        "fields": [
            _f("provider", "Provider", "text", required=True),
            _f("tarif", "Tarif", "text"),
            _f(
                "anschlussart",
                "Anschlussart",
                "select",
                options=["Glasfaser", "DSL", "Kabel", "Mobilfunk", "Satellit", "Sonstiges"],
            ),
            _f("download", "Download (Mbit/s)", "number"),
            _f("upload", "Upload (Mbit/s)", "number"),
            _f("router", "Router / Modem", "asset"),
            _f("feste_ip", "Feste IP / Bereich", "text"),
            _f("dns_namen", "DNS-Namen auf dieser IP", "text"),
            _f("portweiterleitungen", "Portweiterleitungen", "markdown"),
            _f("kundennummer", "Kundennummer", "text"),
            _f("portal", "Kundenportal", "url"),
            _f("portal_benutzer", "Benutzer Kundenportal", "text"),
            _f("portal_kennwort", "Kennwort Kundenportal", "secret"),
            _f("vertrag_bis", "Vertrag läuft bis", "date", expiry=True),
            BEMERKUNGEN,
        ],
    },
    {
        "key": "wlan",
        "name": "WLAN",
        "icon": "wifi",
        "description": "Funknetze mit SSID und Kennwort; zeigt auf Wunsch einen QR-Code "
        "zum Verbinden.",
        "fields": [
            _f("ssid", "SSID", "text", required=True),
            _f("zweck", "Zweck", "select", options=["Clients", "Gast", "IoT", "Sonstiges"]),
            _f("netz", "Netz", "network"),
            _f(
                "sicherheit",
                "Sicherheit",
                "select",
                options=["WPA3", "WPA2/WPA3", "WPA2", "Offen"],
            ),
            _f("kennwort", "Kennwort", "secret"),
            _f("versteckt", "Versteckte SSID", "bool"),
            _f("access_points", "Access-Points", "asset", multiple=True),
            BEMERKUNGEN,
        ],
    },
    {
        "key": "email",
        "name": "E-Mail und Provider",
        "icon": "mail",
        "description": "Maildomain, Server, Kundenzugang und DynDNS.",
        "fields": [
            _f("domain", "Maildomain", "text", required=True),
            _f("provider", "Provider", "text"),
            _f("eingang", "Posteingangsserver", "text", help="z. B. imap.example.de:993"),
            _f("ausgang", "Postausgangsserver", "text", help="z. B. smtp.example.de:465"),
            _f("abruf", "Art des Abrufs", "select", options=["IMAP", "POP3", "Exchange"]),
            _f("postfaecher", "Art der Postfächer", "text"),
            _f("webmail", "Webmail / Kundencenter", "url"),
            _f("kundennummer", "Kundennummer", "text"),
            _f("kennwort", "Kennwort Kundencenter", "secret"),
            _f("service_pin", "Service-PIN", "secret"),
            _f("dyndns_host", "DynDNS-Name", "text"),
            _f("dyndns_benutzer", "DynDNS-Benutzer", "text"),
            _f("dyndns_kennwort", "DynDNS-Kennwort", "secret"),
            BEMERKUNGEN,
        ],
    },
    {
        "key": "lizenz",
        "name": "Lizenz",
        "icon": "key",
        "description": "Windows-, Office- und andere Lizenzen mit verschlüsseltem Schlüssel.",
        "fields": [
            _f("produkt", "Produkt", "text", required=True, help="z. B. Windows 11 Pro"),
            _f(
                "modell",
                "Lizenzmodell",
                "select",
                options=["OEM", "Retail", "Volumen", "Abonnement", "Digital", "Sonstiges"],
            ),
            _f("schluessel", "Lizenzschlüssel", "secret"),
            _f("menge", "Menge", "number"),
            _f("geraete", "Installiert auf", "asset", multiple=True),
            _f("zugeteilt", "Zugeteilt an", "text"),
            _f("kaufdatum", "Kaufdatum", "date"),
            _f("ablauf", "Läuft ab am", "date", expiry=True),
            BEMERKUNGEN,
        ],
    },
    {
        "key": "usv",
        "name": "USV",
        "icon": "battery",
        "description": "Unterbrechungsfreie Stromversorgung mit Batteriewechsel und "
        "Shutdown-Konfiguration.",
        "fields": [
            _f("geraet", "Gerät", "asset"),
            _f("modell", "Hersteller / Modell", "text"),
            _f(
                "kommunikation",
                "Anschlussart (Kommunikation)",
                "select",
                options=["USB", "Netzwerk", "Seriell", "Keine"],
            ),
            _f("angeschlossen", "Angeschlossene Geräte (Strom)", "asset", multiple=True),
            _f("software", "Software installiert auf", "asset"),
            _f("shutdown", "Shutdown-Konfiguration", "markdown"),
            _f("kennwort", "Kennwort Verwaltung", "secret"),
            _f("batterie_getauscht", "Batterien getauscht am", "date"),
            _f("batterie_faellig", "Nächster Batteriewechsel", "date", expiry=True),
            BEMERKUNGEN,
        ],
    },
    {
        "key": "sicherung",
        "name": "Sicherungskonzept",
        "icon": "archive",
        "description": "Was wird wohin gesichert, wie oft, und wie kommt man an die Daten.",
        "fields": [
            _f("quellen", "Gesicherte Systeme", "asset", multiple=True),
            _f("ziel", "Ziel", "text", required=True, help="z. B. Hetzner StorageBox, PBS"),
            _f(
                "werkzeug",
                "Werkzeug",
                "select",
                options=[
                    "Proxmox Backup Server",
                    "vzdump",
                    "rsync",
                    "restic",
                    "borg",
                    "Sonstiges",
                ],
            ),
            _f("turnus", "Turnus", "text", help="z. B. täglich 02:00"),
            _f("aufbewahrung", "Aufbewahrung", "text"),
            _f("offsite", "Kopie außer Haus", "bool"),
            _f("ziel_adresse", "Adresse des Ziels", "text"),
            _f("ziel_benutzer", "Benutzer am Ziel", "text"),
            _f("ziel_kennwort", "Kennwort am Ziel", "secret"),
            _f("schluessel", "Verschlüsselungsschlüssel", "secret"),
            _f("letzter_test", "Letzter Wiederherstellungstest", "date"),
            _f("naechster_test", "Nächster Wiederherstellungstest", "date", expiry=True),
            _f("ablauf", "Wiederherstellung (Ablauf)", "markdown"),
            BEMERKUNGEN,
        ],
    },
    {
        "key": "software",
        "name": "Software-Anleitung",
        "icon": "book",
        "description": "Installation, Benutzeranlage, Update-Routine und häufige Fehler "
        "einer Anwendung.",
        "fields": [
            _f("hersteller", "Hersteller", "text"),
            _f("server", "Server", "asset", multiple=True),
            _f("webzugriff", "Webzugriff", "url"),
            _f("installation", "Server-Installation", "markdown"),
            _f("client", "Client-Installation", "markdown"),
            _f("benutzer", "Benutzer-Anlage", "markdown"),
            _f("update", "Update-Routine", "markdown"),
            _f("faq", "FAQ / Häufige Fehler", "markdown"),
            _f("datenbank", "Datenbank", "text", help="Name und Benutzer, kein Kennwort"),
            _f("datenbank_kennwort", "Datenbank-Kennwort", "secret"),
            _f("wiederherstellung", "Wiederherstellungsschlüssel", "secret"),
            BEMERKUNGEN,
        ],
    },
    {
        "key": "konto",
        "name": "Konto",
        "icon": "user",
        "description": "Persönliche Konten (Microsoft, Google …) und gemeinsam genutzte "
        "Postfächer.",
        "fields": [
            _f(
                "typ",
                "Kontotyp",
                "select",
                required=True,
                options=[
                    "Microsoft-Konto",
                    "Google-Konto",
                    "Apple-ID",
                    "E-Mail-Postfach",
                    "Lokales Konto",
                    "Sonstiges",
                ],
            ),
            _f("person", "Person", "text"),
            _f("anmeldename", "Anmeldename / E-Mail", "text"),
            _f("kennwort", "Kennwort", "secret"),
            _f("windows_benutzer", "Technischer Benutzername (Windows)", "text"),
            _f("verwendung", "Verwendung", "text"),
            _f("zwei_faktor", "Zwei-Faktor aktiv", "bool"),
            _f("wiederherstellung", "Wiederherstellungscode", "secret"),
            BEMERKUNGEN,
        ],
    },
]
