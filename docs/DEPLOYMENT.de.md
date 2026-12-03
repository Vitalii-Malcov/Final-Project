# Deployment auf AWS (EC2 + RDS)

Diese Anleitung beschreibt, wie die Rental Housing API im Internet betrieben wird, unabhängig vom
Rechner des Entwicklers.

## Architektur

```
Internet --HTTPS (443)--> Nginx --> Gunicorn/Django (Container "web") --TLS (3306)--> Amazon RDS MySQL 8.4 (privat)
           HTTP (80) -> Weiterleitung auf HTTPS (+ Let's-Encrypt-Prüfung)
```

| Komponente | Details |
|---|---|
| Server | AWS EC2 `t3.micro` (x86_64), Ubuntu 24.04 LTS, Datenträger gp3 16 GB, CPU-Guthaben **Standard** (kein Unlimited), 2 GB Swap, Region eu-central-1 (Frankfurt), Elastic IP |
| Datenbank | Amazon RDS MySQL 8.4, **privat** (nicht öffentlich erreichbar), Port 3306 nur von der Sicherheitsgruppe der EC2-Instanz, nur per TLS (`VERIFY_IDENTITY`, Zertifikat `certs/rds-ca.pem`) |
| Webserver | Nginx (TLS, Rate-Limits, Weiterleitung, Docker-DNS) |
| Anwendung | Gunicorn (2 Worker), WhiteNoise für statische Dateien (Django Admin) |
| Zertifikat | Let's Encrypt (kostenlos), automatische Erneuerung durch den Container `certbot` |
| Docker-Images | Versionen fixiert: Python 3.14.10, MySQL 8.4.13 (nur lokal), Nginx 1.27.5, Certbot 5.10.0 |

Sicherheit: Debug ist aus, `SECRET_KEY` wird zufällig erzeugt (64 Zeichen), Cookies sind `Secure`,
HSTS ist aktiv, Gunicorn ist nicht aus dem Internet erreichbar. Der Server startet nicht, wenn `DEBUG=True`,
ein zu kurzer `SECRET_KEY` oder `ALLOWED_HOSTS=*` gesetzt ist.

### Rate-Limiting (Nginx, pro IP, Antwort bei Überschreitung: HTTP 429)

| Pfad | Limit | Burst |
|---|---|---|
| `/api/v1/auth/login/` und `/admin/login/` | 5 pro Minute | 5 |
| `/api/v1/auth/register/` | 10 pro Minute | 10 |
| `/api/v1/auth/refresh/` | 30 pro Minute | 10 |
| alle anderen Pfade | 20 pro Sekunde | 40 |

Swagger, ReDoc und normale Demo-Abläufe bleiben unbeeinträchtigt. Bei 429 eine Minute warten.

## Für die Prüfung (Lehrkraft)

- Basis-URL der API: `https://<DOMAIN>/api/v1/` (Postman-Variable `base_url` **ohne** abschließenden Schrägstrich:
  `https://<DOMAIN>/api/v1`; die Endpunkte enden mit `/`).
- Swagger: `https://<DOMAIN>/api/docs/`, ReDoc: `https://<DOMAIN>/api/redoc/`
- Django Admin: `https://<DOMAIN>/admin/`
- Die Zugangsdaten (Admin und Demo-Benutzer) werden separat und nicht im Repository übergeben.
- Schneller Test: `GET https://<DOMAIN>/api/v1/listings/` liefert die Liste der Inserate (öffentlich).
  Geschützte Endpunkte (z. B. `/api/v1/bookings/`) antworten ohne Token mit 401.

### Postman

Sammlung: `postman/rental-housing.postman_collection.json`, Umgebungen: `rental-housing.local` (`http://127.0.0.1:8000/api/v1`)
und `rental-housing.aws` (Variable `base_url`).

- **Nur lokal ausführen:** die Ordner **A bis E** (legen Testbenutzer und Testinserate an, enthalten Lösch- und Konfliktszenarien).
- Ordner **F** setzt die Demo-Daten aus `seed_demo` und Demo-Konten voraus; er darf auch auf AWS laufen (höchstens zwei Demo-Bewertungen, Wiederholung ist sicher: 409).
- **Auf AWS ist der vollständige Lauf der Sammlung verboten.** Dort nur Ordner F und einzelne lesende Anfragen ausführen
  (z. B. 0.1, B11, B16, C24, G4). Keine Last- oder Zerstörungstests gegen Produktion.
- Vollständiger Lauf lokal (separate lokale Datenbank): `npx newman run postman/rental-housing.postman_collection.json -e postman/rental-housing.local.postman_environment.json`.

## Einmalige Einrichtung (Entwickler)

Wichtig: Änderungen an der Infrastruktur (RDS ändern, Ports öffnen, Instanztyp, neue Ressourcen, Löschen) werden nicht
nebenbei gemacht, sondern **jeweils einzeln abgestimmt und freigegeben**. Die IAM-Richtlinien in `deploy/aws/` erlauben
absichtlich nur einen kleinen Teil (siehe unten).

### 1. Netzwerk und Sicherheitsgruppen (AWS Console)

1. EC2 starten: Ubuntu 24.04 LTS **x86_64** (das AMI muss zur IAM-Richtlinie `deploy/aws/iam-policy.json` passen), Typ **`t3.micro`**,
   Datenträger **gp3, höchstens 16 GB**, eigenes Schlüsselpaar, CPU-Guthaben **Standard**.
2. **Elastic IP** zuweisen und der Instanz zuordnen (feste öffentliche Adresse).
3. Sicherheitsgruppe der EC2-Instanz (eingehend): Port **22** nur von der eigenen IP, Port **80** und **443** von überall.
4. Sicherheitsgruppe der RDS-Instanz (`rental-housing-sg`): Regel für Port **3306** mit Quelle = *Sicherheitsgruppe der
   EC2-Instanz* (nicht `0.0.0.0/0`). Die RDS-Instanz bleibt **nicht öffentlich** (`PubliclyAccessible=false`).
5. Ohne eigene Domain: Hostname aus der Elastic IP bilden, z. B. IP `3.120.1.2` ergibt `3-120-1-2.sslip.io`
   (löst automatisch auf die IP auf, Let's Encrypt stellt dafür ein gültiges Zertifikat aus).

### 2. Server vorbereiten und Code übertragen

Auf dem Server gibt es **kein Git-Repository**: der Code kommt als Archiv per SSH. Das Server-Verzeichnis nicht
in ein Git-Repository verwandeln.

```bash
# auf dem PC, im Repository, nach dem Commit:
ssh -i <schluessel>.pem ubuntu@<ELASTIC-IP> 'mkdir -p ~/Final-Project'
git archive HEAD | ssh -i <schluessel>.pem ubuntu@<ELASTIC-IP> 'tar -xf - -C ~/Final-Project'
# auf dem Server:
cd ~/Final-Project
bash deploy/ec2-setup.sh        # Docker, Swap, Cron; danach ab- und wieder anmelden
```

Das Zertifikat der RDS-Verbindung (`certs/rds-ca.pem`) liegt im Repository (öffentliches CA-Bundle, kein Geheimnis).

### 3. Zugangsdaten anlegen

```bash
bash deploy/make-env.sh
```

Das Skript fragt Domain, E-Mail (optional), RDS-Endpoint und Datenbankpasswort (verdeckt) ab, erzeugt den `SECRET_KEY`
und schreibt `.env.production` (Rechte 600). Die Datei ist in `.gitignore` und wird nie committet.

### 4. HTTPS-Zertifikat und Start

```bash
bash deploy/init-https.sh
```

`init-https.sh` liest `DOMAIN` (Pflicht, gültiger Hostname) und `LETSENCRYPT_EMAIL` (optional: ohne E-Mail wird ohne
Kontaktadresse registriert) aus `.env.production`. Auf einem laufenden Server **nicht erneut ausführen**: das
Zertifikat ist bereits vorhanden.

Probelauf ohne Let's-Encrypt-Limits: `STAGING=1 bash deploy/init-https.sh`. Danach, um das Test-Zertifikat zu entfernen:

```bash
docker compose --env-file .env.production -f docker-compose.ec2.yml down -v
```

> **WARNUNG:** `docker compose down -v` löscht Docker-Volumes, einschließlich der Volumes mit den Let's-Encrypt-Zertifikaten.
> Auf einem laufenden Produktionssystem nicht ausführen, ohne besonderen Grund.

Beim ersten Start wendet der Container `web` automatisch alle Datenbank-Migrationen auf RDS an
(vorher in der AWS Console einen RDS-Snapshot erstellen).

### 5. Administrator

```bash
docker compose --env-file .env.production -f docker-compose.ec2.yml exec web python manage.py createsuperuser
# oder Passwort ändern:
docker compose --env-file .env.production -f docker-compose.ec2.yml exec web python manage.py changepassword <email>
```

## Update, Healthcheck und Rollback

### Update (vom PC aus)

```bash
DEPLOY_HOST=ubuntu@<ELASTIC-IP> bash deploy/push.sh
```

1. `push.sh` verlangt einen sauberen Stand (Version = Git-Commit-SHA) und lädt `git archive HEAD` nach `~/Final-Project.incoming`
   (nur committete Dateien: keine `.env`-Dateien, keine privaten Notizen).
2. Auf dem Server startet `deploy.sh` aus diesem Verzeichnis:
   aktuelle Version und laufendes Image feststellen → neues Image **neben** dem laufenden bauen → Prüfungen mit dem neuen Image
   (`check --deploy`, `makemigrations --check`, OpenAPI-Validierung, `nginx -t`, offene Migrationen) →
   **Rücksicherung anlegen** → umschalten → auf `healthy` warten → HTTP- und HTTPS-Prüfung (Weiterleitung, API, Swagger, Schema).
3. Schlägt eine Prüfung nach dem Umschalten fehl, rollt das Skript **automatisch** zurück (wenn das sicher ist, siehe Migrationen).
4. Erst nach Erfolg wird aufgeräumt (`docker image prune` nur für Images ohne Tag; das Image `:rollback` bleibt erhalten).

### Healthcheck

Der Container `web` hat einen Docker-Healthcheck: `GET /api/v1/listings/` (öffentlich, ohne Suchbegriff, ohne JWT) an Gunicorn.
Er liest aus der Datenbank (prüft also Gunicorn, Django und RDS), schreibt nichts (keine Suchhistorie, keine Ansichten),
gibt keine Geheimnisse aus, hat 5 s Timeout und 90 s Startzeit (`start_period`). Status: `docker compose ... ps` (Spalte `healthy`).

### Rollback

```bash
bash ~/Final-Project/deploy/rollback.sh
```

- Die Rücksicherung legt `deploy.sh` vor **jedem** Update automatisch an: Code in `~/Final-Project.rollback` **ohne** `.env*`, `certs`,
  `.git`, Schlüssel und lokale Datenbanken; das vorher laufende Docker-Image mit dem Tag `:rollback`. Es muss nichts manuell vorbereitet werden.
- Der Code wird **exakt** wiederhergestellt (Dateien, die die neue Version hinzugefügt hat, werden entfernt).
  `.env.production`, `certs/` und die Let's-Encrypt-Zertifikate (Docker-Volume) bleiben unverändert.
- Nach dem Rollback laufen dieselben Prüfungen (healthy, HTTP/HTTPS).

**Rollback und Datenbank-Migrationen.** Ein Docker-Rollback ist **kein** Rollback von MySQL. Enthält die neue Version Migrationen:

1. `deploy.sh` bricht **vor** jeder Änderung ab und verlangt `--allow-migrations`.
2. Vorher einen RDS-Snapshot anlegen und prüfen, dass er `available` ist; prüfen, ob die alte Version mit dem neuen Schema läuft.
3. Mit `--allow-migrations` ist der automatische Rollback abgeschaltet, und `rollback.sh` bricht mit einer Erklärung ab.
4. Wiederherstellung aus dem Snapshot oder Rückwärts-Migrationen auf Produktion macht niemand automatisch: das entscheidet ein Mensch.

Tests des Update-/Rollback-Mechanismus laufen ausschließlich in einer **lokalen** Testumgebung, nie als Fehlersimulation auf dem AWS-Server.

## Betrieb

| Aktion | Befehl (im Projektordner auf dem Server) |
|---|---|
| Update nach neuem Commit | auf dem PC: `DEPLOY_HOST=ubuntu@<ELASTIC-IP> bash deploy/push.sh` |
| Rollback | `bash deploy/rollback.sh` |
| Status | `docker compose --env-file .env.production -f docker-compose.ec2.yml ps` |
| Logs | `docker compose --env-file .env.production -f docker-compose.ec2.yml logs -f web` |
| Stoppen (Daten in RDS bleiben) | `docker compose --env-file .env.production -f docker-compose.ec2.yml stop` |
| Wieder starten | `docker compose --env-file .env.production -f docker-compose.ec2.yml up -d` |

### Sicherung, Stoppen und Löschen der Infrastruktur

- Vor Änderungen immer einen RDS-Snapshot anlegen und auf `available` warten.
- Eine **gestoppte RDS-Instanz wird von AWS nach 7 Tagen automatisch wieder gestartet**; Speicher, Snapshots und Elastic IP kosten weiter Guthaben.
- Stoppen und Löschen von RDS/EC2 erlauben die IAM-Richtlinien absichtlich nicht (Deny auf Löschen). Die genaue, sichere Reihenfolge
  (Snapshot → App stoppen → RDS stoppen → Elastic IP trennen und freigeben → EC2 beenden → Sicherheitsgruppe löschen → Reste und Kosten prüfen)
  steht in `deploy/aws/RUNBOOK.md`. Jede Änderung der Infrastruktur wird vorher einzeln abgestimmt.

### IAM-Richtlinien (Least Privilege)

| Datei | Zweck |
|---|---|
| `deploy/aws/iam-policy.json` | Einrichtung: genau eine `t3.micro` (gp3 ≤ 16 GB, markierte Ressourcen), Elastic IP, Sicherheitsgruppen, Start/Stopp; **Deny** auf Löschen |
| `deploy/aws/iam-policy-teardown.json` | Abbau (nur nach Freigabe; die Hauptrichtlinie muss dafür getrennt werden) |
| `deploy/aws/iam-policy-operations.json` | Vorschlag für den laufenden Betrieb: nur lesen, Start/Stopp, Snapshot; kein Ändern von RDS, Credits oder Sicherheitsgruppen (nicht angewendet) |

Alle enthalten den Nur-Lese-Block `ec2:Describe*`, `rds:DescribeDBInstances`. Bekannte Grenzen der Einrichtungsrichtlinie:
`rds:ModifyDBInstance` und das Ändern der RDS-Sicherheitsgruppe sind ohne Bedingungen erlaubt, und `ModifyInstanceCreditSpecification` erlaubt
auch `unlimited`. Details: `deploy/aws/RUNBOOK.md`, Abschnitt Audit.

## Lokale Entwicklung bleibt unverändert

- `docker compose up -d` (Datei `docker-compose.yml`): lokale MySQL 8.4 im Container, `.env` wie bisher. Der lokale Server läuft auf Port **8000**
  (`http://localhost:8000/api/v1/`), die Datenbank für die IDE auf `127.0.0.1:3366`.
- `USE_HTTPS` ist lokal nicht gesetzt (Standard `False`): keine HTTPS-Pflicht, Tests laufen wie gewohnt.
- **Tests niemals gegen RDS ausführen**, sondern lokal: `docker compose run --rm web python manage.py test`.
- Die lokale Test-Datenbank: Django legt `test_rental_housing` selbst an. Der Benutzer braucht dafür das Recht auf `test_*`
  (einmalig als root):
  ```sql
  GRANT ALL PRIVILEGES ON `test\_rental_housing`.* TO 'rental_user'@'%';
  ```
  Ohne dieses Recht: separaten, temporären MySQL-Container mit zufälligen Zugangsdaten starten und danach wieder entfernen.
- `docker-compose.aws.yaml` ist **kein** Produktionsstack: Es startet nur lokales Django gegen RDS über einen SSH-Tunnel
  (Werte aus `.env.aws`, TLS bleibt aktiv). Anleitung: `deploy/aws/RUNBOOK.md`, Abschnitt 1.

## Fehlersuche

| Symptom | Ursache und Lösung |
|---|---|
| `init-https.sh` meldet Zertifikatsfehler | DNS zeigt nicht auf die Elastic IP oder Port 80 ist in der Sicherheitsgruppe zu |
| 502 Bad Gateway | Container `web` startet noch oder ist abgestürzt: Logs ansehen (meist Datenbankverbindung). Nginx löst `web` per Docker-DNS (`resolver 127.0.0.11`) neu auf, ein Nginx-Neustart ist nach dem Neuerstellen von `web` nicht nötig |
| `Can't connect to MySQL server` | RDS-Sicherheitsgruppe lässt die EC2-Sicherheitsgruppe nicht auf Port 3306 zu |
| 400 Bad Request | `ALLOWED_HOSTS` enthält den verwendeten Hostnamen nicht |
| 403 CSRF im Admin | `CSRF_TRUSTED_ORIGINS` muss `https://<DOMAIN>` enthalten |
| 429 Too Many Requests | Rate-Limit von Nginx (siehe Tabelle oben), eine Minute warten |
| `deploy.sh` bricht wegen Migrationen ab | Neue Migrationen: Snapshot anlegen, dann `--allow-migrations` (siehe Rollback und Migrationen) |
