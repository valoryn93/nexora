# Sicherheitsprüfung Nexora 1.2.0

Stand: 18.12.2026. Grundlage: OWASP ASVS 4.0.3 (Stufe 2, soweit zutreffend), OWASP Top 10
2021, OWASP Cryptographic Storage Cheat Sheet und OWASP Password Storage Cheat Sheet. Die
Prüfungen bis 1.1.0 gelten weiter; hier stehen die neuen Angriffsflächen.

Neue Angriffsflächen seit 1.1.0:

- Frei definierbare Vorlagen (Felddefinitionen als JSON, von Admins gepflegt)
- Einträge mit Feldwerten (JSONB), Verweisen und **verschlüsselten Geheimnisfeldern**
- Weitere Geheimnisse an Zugängen (PIN, Wiederherstellungsschlüssel …)
- WLAN-QR-Code (enthält das Kennwort)
- **Notfallexport**: alle Geheimnisse im Klartext in einem verschlüsselten Archiv
- Standorte, neue Netzfelder, Suche über Feldinhalte

## Bedrohungsmodell

- **Read-only-Benutzer** will Geheimnisse lesen, Vorlagen ändern oder den Export auslösen.
- **Admin-Sitzung in fremder Hand** (offener Browser, gestohlenes Cookie) will alle
  Passwörter auf einmal abziehen.
- **Angreifer mit Datenbank-Lesezugriff** (z. B. Datenbank-Backup) sucht Klartext.
- **Gestohlenes Notfallarchiv** (USB-Stick verloren) wird offline angegriffen.
- **Manipulierte Eingaben** in Felddefinitionen und Feldwerten (XSS, Injection,
  übergroße Daten, Verweise auf fremde Objekte).

## Ergebnisse

1. **Speicherung der Geheimnisse** (ASVS V6.2, V8.3): Schweregrad hoch, umgesetzt und
   getestet. Geheimnisfelder stehen nie in `doc_record.values`, sondern einzeln im
   Secret-Speicher (AES-256-GCM, AAD aus ID und Zweck `doc_record.secret` bzw.
   `access_ref.extra`). Ein Geheimnis in `values` wird als unbekanntes Feld abgelehnt.
   Löschen eines Eintrags, Zugangs, Felds oder Werts löscht die Chiffrate mit (Test zählt
   die Zeilen in `secret`). Test: `test_knowledge.py`.
2. **Zugriff auf Geheimnisse** (ASVS V4.1, V4.2): hoch, umgesetzt und getestet. Abruf,
   WLAN-QR-Code und Notfallexport verlangen das Recht „Passwörter abrufen“, das auch für
   Admins einzeln vergeben wird. Schreiben (Vorlagen, Einträge, Standorte, Geheimnisse) nur
   für Admins. Antworten mit Geheimnissen tragen `Cache-Control: no-store`. Jeder Abruf
   steht im Audit-Log, **ohne Wert** (Test prüft die Audit-Details auf den Klartext).
3. **Notfallexport** (ASVS V2.2, V6.2, V8.3): hoch, umgesetzt und getestet.
   - Erneute Eingabe des Anmeldepassworts (schützt vor übernommener Sitzung); falsches
     Passwort wird abgelehnt und im Audit-Log festgehalten.
   - Passphrase nach der Passwortrichtlinie (12–128 Zeichen, nicht verbreitet, nicht der
     Benutzername) und ungleich dem Anmeldepasswort.
   - 7z mit AES-256-CBC, Schlüssel per SHA-256 über 2^19 Runden (Verfahren von 7-Zip),
     zufälliger IV je Datenblock, **auch Dateinamen verschlüsselt**. Eigene Umsetzung auf
     Basis von `cryptography`, ohne neue Laufzeitpakete; gegen py7zr und echtes 7-Zip
     (p7zip 16.02) geprüft, falsche Passphrase scheitert.
   - Klartext entsteht nur im Arbeitsspeicher der API; keine Datei auf der Platte.
   - Passphrase und Inhalte erscheinen weder in Logs noch im Audit-Log (getestet).
4. **Klartextpasswörter in Textfeldern** (ASVS V8.3.4): mittel, umgesetzt und getestet.
   Text- und Markdown-Felder lehnen Muster wie „Passwort: …“ in derselben Zeile ab und
   verweisen auf Geheimnisfelder. Eine Überschrift „Passwort:“ am Zeilenende bleibt
   erlaubt (Anleitungen).
5. **Eingabeprüfung der Vorlagen** (ASVS V5.1): mittel, umgesetzt und getestet. Feste
   Liste von Feldtypen, Schlüsselformat `^[a-z][a-z0-9_]{0,39}$`, höchstens 40 Felder und
   50 Auswahlwerte, keine unbekannten Angaben, Typwechsel bei vorhandenen Einträgen
   gesperrt. Werte werden je Typ geprüft (Länge, Zahl endlich, ISO-Datum, Auswahl aus der
   Liste, URL nur http/https/ssh ohne Passwort, Verweise müssen existieren).
6. **XSS** (ASVS V5.3): mittel, geprüft. Markdown wird wie bisher ohne HTML gerendert,
   Links nur http(s)/mailto; URL-Felder werden nur bei http(s) als Link ausgegeben. Der
   QR-Code ist ein von segno erzeugtes SVG und wird als `<img>` eingebunden, nicht
   inline. Berichtigung (1.2.4): Die CSP lautet `img-src 'self' data:` und erlaubt kein
   `blob:`; die ursprünglich genutzte Blob-URL wurde daher blockiert. Das Bild wird seit
   1.2.4 als data:-Adresse eingebunden, die CSP bleibt unverändert.
7. **Injection in der Suche** (ASVS V5.3.4): mittel, geprüft. Suche über
   `jsonb_path_query_array(values, '$.*')` mit gebundenem ILIKE-Muster; Platzhalter des
   Benutzers werden maskiert. Feldschlüssel und Geheimnisse sind nicht durchsuchbar
   (getestet).
8. **WLAN-QR-Code**: niedrig. Nur für Einträge der Vorlage „WLAN“, nur mit Recht, per
   POST (CSRF-geschützt), `no-store`, im Audit-Log.
9. **Ressourcenverbrauch** (ASVS V11): niedrig. Markdown-Felder max. 50 000 Zeichen,
   Geheimnisse max. 5 000 Zeichen, höchstens 10 weitere Geheimnisse je Zugang, 100
   Verweise je Feld, 500 Einträge je Liste. Der Export läuft in einem Worker-Thread und
   blockiert die API nicht.

## Restrisiken (bewusst akzeptiert)

- Wer die Passphrase des Notfallarchivs errät, hat alle Zugangsdaten. Die Stärke hängt
  an der Passphrase; die Richtlinie verlangt 12 Zeichen. Eine längere Passphrase
  (Satz aus mehreren Wörtern) wird in der Oberfläche empfohlen.
- Ein entpacktes Archiv liegt im Klartext beim Benutzer. Der LIESMICH-Text weist darauf
  hin; technisch lässt sich das nicht verhindern.
- AES-CBC des 7z-Formats hat keine Authentisierung. Für ein offline gelagertes Archiv,
  das nur gelesen wird, ist das vertretbar; 7-Zip prüft CRC32 der Inhalte.
- Feldwerte (ohne Geheimnisse) liegen unverschlüsselt in der Datenbank wie alle anderen
  Inventardaten auch.

## Nicht prüfbar in dieser Umgebung

- Verhalten mit realen Datenmengen (Tausende Einträge) und auf dem Ziel-LXC.
- Öffnen des Archivs mit 7-Zip unter Windows und Keka unter macOS (geprüft: p7zip 16.02
  unter Linux und py7zr).
