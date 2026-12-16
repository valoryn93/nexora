# Sicherheitsprüfung Nexora 0.5.0 (Phase 5: SSH-Discovery)

Stand: 16.12.2026. Neue Angriffsflächen in dieser Version:

- der private SSH-Schlüssel von Nexora,
- der Zugang auf den Zielsystemen (Konto, sudo-Regel, Helper),
- Hostkey-Vertrauen,
- Verarbeitung von Ausgaben fremder Systeme,
- Setup-Skript-Erzeugung,
- neue API-Endpunkte.

## Bedrohungsmodell

- Angreifer im Netz gibt sich als Zielsystem aus (MITM), um eine Anmeldung abzufangen oder falsche Daten unterzuschieben.
- Ein kompromittiertes Zielsystem liefert manipulierte, übergroße oder langsame Ausgaben.
- Der Schlüssel von Nexora gelangt in falsche Hände.
- Ein Read-only-Benutzer versucht, Ziele oder Hostkeys zu ändern.
- Einschleusen von Shell-Code über Werte im Setup-Skript.

## Ergebnisse

1. **MITM beim ersten Kontakt und danach** – hoch – **umgesetzt**.
   - Beim ersten Kontakt liest Nexora nur den Hostkey (`get_server_host_key`), ohne Anmeldung, und speichert ihn als „wartend“. Erst die Bestätigung durch einen Admin übernimmt ihn. Dabei muss der übergebene Fingerabdruck mit dem wartenden übereinstimmen, was Austausch während der Bestätigung verhindert.
   - Danach ist genau dieser Schlüssel vertrauenswürdig, und die Algorithmen sind auf seinen Typ festgelegt.
   - Weicht der Hostkey ab, bricht Nexora vor der Anmeldung ab. Es führt keinen Befehl aus und versucht nicht neu.
   - Getestet: `test_changed_host_key_is_rejected` (keine Anmeldeversuche, keine Befehle) und `test_full_ssh_flow`.

2. **Rechte auf dem Zielsystem** – hoch – **umgesetzt und real geprüft**.
   - Das Konto `nexora-ro` hat kein Passwort (gesperrt). Der Schlüssel gilt mit `from="<Nexora>",restrict`: kein PTY, keine Weiterleitungen, kein Agent, Anmeldung nur von der angegebenen Adresse.
   - sudo erlaubt ausschließlich `/usr/local/sbin/nexora-helper inventory`. Die Regel wird vor der Installation mit `visudo -c` geprüft.
   - Der Helper nimmt keine weiteren Argumente an, setzt `PATH` fest und ruft nur `ss` und `docker ps` auf.
   - Real auf einem Ubuntu-System mit OpenSSH geprüft:
     - `sudo cat /etc/shadow` wird abgelehnt.
     - Der Helper mit Zusatzargument wird abgelehnt.
     - Schreiben nach `/etc` wird abgelehnt.
     - Mit `from=10.9.9.9` wird die Anmeldung von 127.0.0.1 abgelehnt.
     - `--remove` entfernt Konto, Helper und sudo-Regel.
   - **Verbleibendes Risiko (akzeptiert):** `docker ps` als root liest Containernamen, Images und Labels. Umgebungsvariablen und Geheimnisse der Container liest Nexora nicht. Die Gruppe `docker` wird nie vergeben.

3. **Shell-Injection über das Setup-Skript** – hoch – **behoben**.
   - Die Quelladresse muss eine IP-Adresse oder ein Netz sein (Python `ipaddress`). Der öffentliche Schlüssel muss genau dem Ed25519-Format entsprechen.
   - Beide Werte stehen in einfachen Anführungszeichen, die nicht vorkommen können. Der Helper wird als Here-Doc mit gequotetem Begrenzer eingebettet.
   - Getestet mit Injektionsversuchen in `test_setup_script_rendering` und `test_identity_and_setup_script`. Zusätzlich prüft `sh -n` die Syntax.

4. **Schutz des privaten Schlüssels** – hoch – **umgesetzt**.
   - Gespeichert wird mit AES-256-GCM im Secret-Speicher. Er wird nie ausgegeben, nur der Worker entschlüsselt ihn zur Laufzeit.
   - Beim Wechsel wird der alte gelöscht. Erzeugen und Wechsel stehen im Audit-Log, nur mit Fingerabdruck.
   - Nexora nutzt keinen SSH-Agent und keine lokale `~/.ssh/config`. Andere Anmeldeverfahren als Schlüssel sind abgeschaltet.

5. **Manipulierte Ausgaben der Zielsysteme** – mittel – **umgesetzt**.
   - Es laufen nur feste Befehle ohne Benutzereingaben.
   - Je Befehl gelten ein Zeitlimit (120 s) und eine Größengrenze (16 MiB), stderr ist auf 64 KiB begrenzt. Getestet: `test_output_limit`.
   - Die Parser überspringen unbekannte Zeilen und kürzen alle Felder: Paketnamen per Regex, Versionen 128 Zeichen, Listen auf 500 bzw. 1000 Einträge.
   - Die Oberfläche gibt alles als Text aus (React, strikte CSP).

6. **SSRF / unerwünschte Ziele** – mittel – **umgesetzt**. Die Zieladressen durchlaufen dieselbe Prüfung wie bei der API-Discovery (kein Loopback, Link-Local, Multicast, reservierte Adressen).

7. **Zugriffskontrolle** – **geprüft**.
   - Lesen dürfen beide Rollen. Das Setup-Skript ist nur für Admins abrufbar, ebenso Schlüssel, Ziele, Hostkeys, Abfragen und Zeitplan (`test_ssh_permissions_and_validation`).
   - Für Änderungen an Zielen gilt die Versionsprüfung per If-Match. Ein Wechsel von Adresse oder Port verwirft den bestätigten Hostkey.

8. **Freigabe in Mengen** – niedrig – **umgesetzt**. Jeder Fund läuft in einem eigenen Sicherungspunkt, sodass ein Fehler die übrigen nicht verändert. Höchstens 500 IDs je Aufruf.

9. **Fehler im HTTPS-Client (gefunden bei der Prüfung)** – mittel – **behoben**. Das chunked-Einlesen war quadratisch (Rechenzeit-Angriff innerhalb der Größengrenze möglich) und lehnte Antworten über 64 KiB fälschlich ab. Ein Regressionstest liegt vor, der mit dem alten Stand fehlschlägt.

## Abhängigkeiten

- Neu: `asyncssh` 2.24.2.
- `pip-audit`: keine bekannten Schwachstellen.
- `npm audit`: 0 Schwachstellen.

## Nicht überprüfbar in dieser Umgebung

- Betrieb auf Debian 13 mit systemd. Im Testsystem gab es keinen systemd-Bus, deshalb fehlte die Dienste-Liste dort, wie erwartet mit Hinweis.
- Docker mit laufendem Daemon. Der Fall „Docker vorhanden, Daemon nicht erreichbar“ wurde real geprüft, das Format der Container-Liste mit aufgezeichneten Ausgaben.
- Proxmox-VE- und PBS-Hosts als SSH-Ziel.
