# Deployment auf AWS (EC2 + RDS)

Diese Anleitung beschreibt, wie die Rental Housing API im Internet betrieben wird, unabhängig vom
Rechner des Entwicklers.

## Architektur

```
Internet --HTTPS (443)--> Nginx --> Gunicorn/Django (Container "web") --TLS (3306)--> Amazon RDS MySQL 8.4
           HTTP (80) -> Weiterleitung auf HTTPS (+ Let's-Encrypt-Prüfung)
```

| Komponente | Details |
|---|---|
| Server | AWS EC2 (Ubuntu 24.04 LTS, ARM `t4g.small` oder `t3.micro`), Region eu-central-1 |
| Datenbank | Amazon RDS MySQL 8.4, `db.t4g.micro`, nur per TLS (`VERIFY_IDENTITY`, Zertifikat `certs/rds-ca.pem`) |
| Webserver | Nginx (TLS, Rate-Limit für Login, Weiterleitung) |
| Anwendung | Gunicorn, WhiteNoise für statische Dateien (Django Admin) |
| Zertifikat | Let's Encrypt (kostenlos), automatische Erneuerung durch den Container `certbot` |

Sicherheit: Debug ist aus, `SECRET_KEY` wird zufällig erzeugt (64 Zeichen), Cookies sind `Secure`,
HSTS ist aktiv, Gunicorn ist nicht aus dem Internet erreichbar, Login und Django Admin sind per
Nginx auf 5 Versuche pro Minute und IP begrenzt. Der Server startet nicht, wenn `DEBUG=True`, ein zu
kurzer `SECRET_KEY` oder `ALLOWED_HOSTS=*` gesetzt ist.

## Für die Prüfung (Lehrkraft)

- Basis-URL der API: `https://<DOMAIN>/api/v1/`
- Django Admin: `https://<DOMAIN>/admin/`
- Die Zugangsdaten (Admin und Testbenutzer) werden separat und nicht im Repository übergeben.
- Postman-Sammlung: `postman/rental-housing.postman_collection.json` (Variable `baseUrl` auf die URL oben setzen).
- Schneller Test: `GET https://<DOMAIN>/api/v1/listings/` liefert die Liste der Inserate (öffentlich).
  Geschützte Endpunkte (z. B. `/api/v1/bookings/`) antworten ohne Token mit 401.

## Einmalige Einrichtung (Entwickler)

### 1. Netzwerk und Sicherheitsgruppen (AWS Console)

1. EC2 starten: Ubuntu 24.04 LTS (arm64 bei `t4g`), mindestens 20 GB Speicher, eigenes Schlüsselpaar.
2. **Elastic IP** zuweisen und der Instanz zuordnen (feste öffentliche Adresse).
3. Sicherheitsgruppe der EC2-Instanz (eingehend): Port **22** nur von der eigenen IP, Port **80** und **443** von überall.
4. Sicherheitsgruppe der RDS-Instanz (`rental-housing-sg`): Regel für Port **3306** mit Quelle = *Sicherheitsgruppe der
   EC2-Instanz* (nicht `0.0.0.0/0`). Die Regel mit der privaten IP des Entwicklers danach entfernen.
5. Ohne eigene Domain: Hostname aus der Elastic IP bilden, z. B. IP `3.120.1.2` ergibt `3-120-1-2.sslip.io`
   (löst automatisch auf die IP auf, Let's Encrypt stellt dafür ein gültiges Zertifikat aus). Alternative:
   kostenlose Subdomain bei duckdns.org auf die Elastic IP zeigen lassen.

### 2. Server vorbereiten

```bash
ssh -i <schluessel>.pem ubuntu@<ELASTIC-IP>
git clone https://github.com/Vitalii-Malcov/Final-Project.git
cd Final-Project
bash deploy/ec2-setup.sh        # Docker, Swap, Cron; danach ab- und wieder anmelden
```

Das Zertifikat der RDS-Verbindung (`certs/rds-ca.pem`) liegt im Repository (öffentliches CA-Bundle, kein Geheimnis).

### 3. Zugangsdaten anlegen

```bash
bash deploy/make-env.sh
```

Das Skript fragt Domain, E-Mail, RDS-Endpoint und Datenbankpasswort (verdeckt) ab, erzeugt den `SECRET_KEY`
und schreibt `.env.production` (Rechte 600). Die Datei ist in `.gitignore` und wird nie committet.

### 4. HTTPS-Zertifikat und Start

```bash
STAGING=1 bash deploy/init-https.sh   # optionaler Probelauf ohne Limits (Zertifikat nicht vertrauenswürdig)
docker compose --env-file .env.production -f docker-compose.ec2.yml down -v   # nur nach einem STAGING-Lauf, dann echter Lauf:
bash deploy/init-https.sh
```

Beim ersten Start wendet der Container `web` automatisch alle Datenbank-Migrationen auf RDS an
(vorher in der AWS Console einen RDS-Snapshot erstellen).

### 5. Administrator

```bash
docker compose --env-file .env.production -f docker-compose.ec2.yml exec web python manage.py createsuperuser
# oder Passwort ändern:
docker compose --env-file .env.production -f docker-compose.ec2.yml exec web python manage.py changepassword <email>
```

## Betrieb

| Aktion | Befehl (im Projektordner auf dem Server) |
|---|---|
| Update nach neuem Commit | `bash deploy/deploy.sh` |
| Status | `docker compose --env-file .env.production -f docker-compose.ec2.yml ps` |
| Logs | `docker compose --env-file .env.production -f docker-compose.ec2.yml logs -f web` |
| Stoppen (Daten in RDS bleiben) | `docker compose --env-file .env.production -f docker-compose.ec2.yml down` |
| Wieder starten | `docker compose --env-file .env.production -f docker-compose.ec2.yml up -d` |

Kosten sparen: Nach der Bewertung EC2 stoppen/beenden, die Elastic IP freigeben und die RDS-Instanz
stoppen (RDS startet nach 7 Tagen automatisch wieder) oder löschen (vorher Snapshot).

## Lokale Entwicklung bleibt unverändert

- `docker compose up -d` (Datei `docker-compose.yml`): lokale MySQL im Container, `.env` wie bisher.
- `USE_HTTPS` ist lokal nicht gesetzt (Standard `False`): keine HTTPS-Pflicht, Tests laufen wie gewohnt.
- Tests niemals gegen RDS ausführen, sondern lokal: `docker compose run --rm web python manage.py test`.

## Fehlersuche

| Symptom | Ursache und Lösung |
|---|---|
| `init-https.sh` meldet Zertifikatsfehler | DNS zeigt nicht auf die Elastic IP oder Port 80 ist in der Sicherheitsgruppe zu |
| 502 Bad Gateway | Container `web` startet noch oder ist abgestürzt: Logs ansehen (meist Datenbankverbindung) |
| `Can't connect to MySQL server` | RDS-Sicherheitsgruppe lässt die EC2-Sicherheitsgruppe nicht auf Port 3306 zu |
| 400 Bad Request | `ALLOWED_HOSTS` enthält den verwendeten Hostnamen nicht |
| 403 CSRF im Admin | `CSRF_TRUSTED_ORIGINS` muss `https://<DOMAIN>` enthalten |
| 429 Too Many Requests | Login-Limit von Nginx (5 pro Minute), eine Minute warten |
