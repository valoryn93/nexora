"""Updates aus GitHub-Releases.

Ablauf und Sicherheitsgrenzen:

* ``github``  – Zugriff auf die GitHub-API (nur api.github.com und die Download-Hosts
  von GitHub, Token nur an api.github.com, Größen- und Zeitgrenzen).
* ``state``   – Token (verschlüsselt), Ergebnis der letzten Prüfung, Auftrag und Status.
* ``apply``   – der Root-Updater. Er übernimmt aus dem Auftrag der Web-Oberfläche nur
  die Versionsnummer; Repository, Download und Prüfung macht er selbst. Eine
  kompromittierte Web-Oberfläche kann so keinen fremden Code als root ausführen.
"""
