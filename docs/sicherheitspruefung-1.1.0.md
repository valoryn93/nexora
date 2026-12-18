# Sicherheitsprüfung Nexora 1.1.0

Stand: 18.12.2026. Grundlage: OWASP ASVS 4.0.3 (Stufe 2, soweit zutreffend), OWASP Top 10
2021 und OWASP-Empfehlungen zu Software-Updates und Lieferkette (A08:2021 Software and Data
Integrity Failures). Die Prüfungen bis 1.0.0 (`sicherheitspruefung-0.2.0.md` bis `-1.0.0.md`)
gelten weiter; hier stehen die neuen Angriffsflächen.

Neue Angriffsflächen seit 1.0.0:

- Update-Funktion: GitHub-API, Download und Installation eines Pakets **als root**
- GitHub-Token (Speicherung, Weitergabe an den Root-Updater)
- Auftragsdatei zwischen API (Dienstbenutzer `nexora-api`) und Root-Updater
- Release-Workflow auf GitHub (Lieferkette)
- Feld „Verbunden mit“ (neue Beziehung, Kreisprüfung)

## Bedrohungsmodell

- **Angreifer mit Kontrolle über die API** (z. B. Codeausführung als `nexora-api` oder
  Zugriff auf die Datenbank) will über die Update-Funktion zu root werden.
- **Admin-Sitzung in fremder Hand** stößt ein Update an oder liest den Token aus.
- **Angreifer im Netz** (Man-in-the-Middle, DNS) liefert ein manipuliertes Paket.
- **Manipuliertes Release** (Pfade außerhalb, Verknüpfungen, Gerätedateien, Entpack-Bombe,
  Dateien ohne Prüfsumme).
- **Rückstufung** auf eine ältere, verwundbare Version.
- **Read-only-Benutzer** will Updates anstoßen oder den Token sehen.

## Architekturentscheidung

Die Web-Oberfläche läuft als unprivilegierter Benutzer und **darf nichts installieren**. Sie
legt nur einen Auftrag ab (`/var/lib/nexora/update-request/request.json`, 0600 im
0700-Ordner von `nexora-api`). `nexora-update.path` startet daraufhin `nexora-update.service`
(root). Der Updater übernimmt aus dem Auftrag **ausschließlich die Versionsnummer** (Format
X.Y.Z). Repository, Grenzwerte und Token-Befehl liest er aus der root-eigenen
`/etc/nexora/nexora.toml`; Release, Download und alle Prüfungen erledigt er selbst. Damit
kann eine kompromittierte API höchstens ein Update auf eine **echte, neuere Version aus dem
konfigurierten Repository** anstoßen – also genau das, was ein Admin ohnehin darf.

## Ergebnisse

1. **Zugriffskontrolle Update-API** (ASVS V4): Schweregrad hoch, umgesetzt und getestet.
   - `GET/POST/PUT/DELETE /system/update…` nur für Admins (Test: Read-only → 403), schreibend
     nur mit CSRF-Token.
   - Installieren nur für die zuletzt geprüfte Version, nur wenn sie neuer ist, ein Paket hat
     und kein Lauf aktiv ist (Tests: 409 ohne Prüfung, falsche Version, zweiter Auftrag).
   - Jeder Auftrag und jede Token-Änderung steht im Audit-Log (ohne Tokenwert).
   - Lesende Benutzer sehen nur den Hinweis „Version X verfügbar“ in der Übersicht.

2. **Schutz des GitHub-Tokens** (ASVS V6, V8): Schweregrad hoch, umgesetzt und getestet.
   - AES-256-GCM mit eigenem Zweck (AAD) im Secret-Speicher; nie in Antworten, Listen,
     Audit-Log oder Protokollen (Tests prüfen Ciphertext, Audit und API-Antwort).
   - Formatprüfung beim Speichern; Eingabefeld vom Typ Passwort, ohne Autovervollständigung.
   - Der Token wird **nur an api.github.com** gesendet, nie an Download-Hosts (Test prüft
     jede Anfrage). Weiterleitungen folgt der Client selbst und nur zu GitHub-Download-Hosts.
   - Empfehlung im Formular: Fine-grained Token nur für dieses Repository, „Contents:
     Read-only“.

3. **Integrität des Pakets** (A08, ASVS V10.3, V12): Schweregrad kritisch, umgesetzt und getestet.
   - Nur HTTPS, nur `api.github.com` und GitHub-Download-Hosts; fremde Weiterleitungen werden
     abgebrochen (Test).
   - Größengrenze beim Download (Standard 512 MiB) und für die Prüfsummendatei (4 KiB).
   - SHA-256 des Pakets gegen die `.sha256`-Datei des Releases (Test: falsche Summe →
     Abbruch, `update.sh` läuft nicht).
   - Nach dem Entpacken wird **jede Datei** gegen die `SHA256SUMS` im Paket geprüft; Dateien
     ohne Prüfsumme sowie fehlende `update.sh`/`install.sh`/`VERSION` führen zum Abbruch
     (Test: manipulierte `update.sh`).
   - `VERSION` im Paket muss zur angeforderten Version passen.
   - Geprüft mit dem echten 1.1.0-Paket aus `build-release.sh`.

4. **Sicheres Entpacken als root** (ASVS V12.3): Schweregrad kritisch, umgesetzt und getestet.
   - Nur reguläre Dateien und Ordner unter `nexora-X.Y.Z/`; keine absoluten Pfade, kein `..`,
     keine Verknüpfungen, keine Gerätedateien (Tests: Pfad-Trick, Symlink).
   - Zusätzlich Python-Filter `data` beim Entpacken.
   - **Befund während der Prüfung (behoben):** Eine Obergrenze für die entpackte Größe
     fehlte; ein kleines, stark komprimiertes Paket hätte den Speicher füllen können.
     Jetzt höchstens 2 GiB und 20 000 Einträge (Test).
   - Arbeitsordner unter `/var/lib/nexora-update/work` (root, 0700), wird nach jedem Lauf
     gelöscht.

5. **Auftragsdatei zwischen Dienstbenutzer und root** (ASVS V12.3, CWE-59): Schweregrad
   hoch, umgesetzt und getestet.
   - **Befund während der Prüfung (behoben):** `/var/lib/nexora` gehört `nexora-api`. Ein
     Angreifer mit diesen Rechten hätte den Auftragsordner durch eine Verknüpfung auf einen
     anderen Ordner ersetzen können; root hätte dort eine Datei `request.json` gelesen und
     gelöscht. Jetzt öffnet der Updater den Ordner selbst mit `O_NOFOLLOW|O_DIRECTORY` und
     liest bzw. löscht relativ zu ihm (Test: ausgetauschter Ordner → nichts gelesen, nichts
     gelöscht, Update abgebrochen).
   - Die Datei selbst wird mit `O_NOFOLLOW` geöffnet, muss regulär und kleiner als 4 KiB sein
     (Test: Verknüpfung auf eine geheime Datei → abgewiesen, Ziel unverändert).
   - Nur die Versionsnummer wird verwendet; der Benutzername nur als Anzeige (gekürzt, nur
     druckbare Zeichen). Ungültige Versionen werden abgewiesen (Test: Shell-Zeichen).
   - Status und Protokoll schreibt root nur in seinen eigenen Ordner
     (`/var/lib/nexora-update`, 0755 root), atomar und ohne Verknüpfungen zu folgen. Die API
     liest sie nur (Größengrenze, keine Verknüpfungen).

6. **Token-Übergabe an root** (CWE-20): Schweregrad mittel, umgesetzt und getestet.
   - Der Updater fragt den Token über `/usr/local/sbin/nexora-manage update-token` ab (läuft
     als Dienstbenutzer). **Befund während der Prüfung (behoben):** Die Ausgabe wurde nicht
     geprüft. Jetzt wird nur ein Wert im Token-Format verwendet; Zeilenumbrüche oder
     Header-Einschleusung führen zum Abbruch (Test). Ein falscher Token kann ohnehin nur die
     Anmeldung bei GitHub beeinflussen, nicht das Repository.

7. **Rückstufung** (A08): Schweregrad mittel, umgesetzt und getestet.
   - API und Updater prüfen unabhängig, dass die Version neuer ist als die installierte
     (Test: ältere Version → abgewiesen). Vorabversionen werden nicht angeboten.

8. **Ausfall während des Updates** (ASVS V1.14, Verfügbarkeit): umgesetzt.
   - `update.sh` sichert vorher und setzt bei Fehlern Programm und Datenbank zurück (bestehende
     Tests 13/13). Ein abgebrochener Lauf gilt nach 2 Stunden als fehlgeschlagen und blockiert
     keine weiteren Updates. `TimeoutStartSec=75min`.

9. **Darstellung von Fremddaten** (ASVS V5.3): umgesetzt.
   - Versionshinweise aus GitHub über die sichere Markdown-Darstellung (kein HTML, keine
     Bilder, Links nur http(s)); Link zum Release nur, wenn er mit `https://github.com/`
     beginnt; Protokollzeilen ohne Steuerzeichen und mit Maskierung bekannter Geheimnisse.

10. **„Verbunden mit“** (ASVS V4, V5): umgesetzt und getestet.
    - Ziel muss existieren, nicht das Asset selbst sein; Kreise werden über beide Ketten
      erkannt (Host-Kette und Topologie-Kette), auch gemischt (Tests).
    - „Läuft auf“ nur auf Geräten, auf denen etwas laufen kann (Test).

11. **Lieferkette: Release-Workflow** (A08): potenzielles Risiko, teilweise umgesetzt.
    - Läuft nur beim Veröffentlichen eines Releases (Rechte am Repository nötig), Tag-Name
      nur über Umgebungsvariable (keine Skript-Einschleusung), prüft Tag gegen Version,
      Rechte `contents: write` nur für diesen Workflow.
    - **Offen:** Die verwendeten Actions sind über Versions-Tags eingebunden, nicht über
      Commit-Hashes. Empfehlung: auf Commit-Hashes festlegen (z. B. per Dependabot).

## Restrisiken

- **Vertrauen in GitHub und das Konto:** Paket und Prüfsumme stammen aus demselben Release.
  Wer Releases im Repository veröffentlichen kann, kann Code verteilen, der als root läuft.
  Eine eigene Signatur (z. B. minisign) ist nicht umgesetzt. Maßnahmen: Zwei-Faktor-Anmeldung
  für das GitHub-Konto, Repository privat oder mit Schreibrechten nur für Dich.
- Das Update unterbricht Nexora für einige Minuten.
- Nicht in dieser Umgebung prüfbar: der komplette Ablauf mit systemd-Path-Unit auf einem
  echten Debian-13-LXC und der Release-Workflow auf GitHub.

## Abhängigkeiten

18.12.2026: `pip-audit --strict` ohne bekannte Schwachstellen; `npm audit` 0 Schwachstellen.
Keine neuen Python- oder npm-Pakete; der GitHub-Client nutzt das vorhandene httpx.

## Gesamtbewertung

Kein bekannter offener Befund mit hohem oder kritischem Schweregrad. Drei Befunde aus dieser
Prüfung (Ordner-Verknüpfung, ungeprüfte Token-Übergabe, fehlende Entpack-Grenze) sind behoben
und durch Tests abgedeckt.
