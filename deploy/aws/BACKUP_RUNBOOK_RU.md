# Локальная резервная копия RDS и проверка восстановления

Когда: после защиты и **не позже 2027-03-01** (Free Plan заканчивается 2027-03-28). Повторить перед любым
изменением данных. Копия содержит персональные данные (e-mail, хеши паролей): хранить вне репозитория,
шифровать, не коммитить. Ничего в AWS не создаётся и не удаляется; нагрузка на RDS минимальна
(`--single-transaction`, без блокировок), трафик через туннель — мегабайты.

Требования: Docker Desktop (образ `mysql:8.4.13` уже используется проектом), SSH-доступ (`rental` через SSM
или `ubuntu@<ELASTIC_IP>`), пароль `rental_user` (в `~/.env.aws.next` или `.env.production` на сервере; не печатать).

## 1. Туннель (окно 1, держать открытым)
```bash
ssh -i ~/.ssh/rental-housing-key.pem -N -L 3307:<RDS_ENDPOINT>:3306 ubuntu@<ELASTIC_IP>   # или: ssh -N -L 3307:<RDS_ENDPOINT>:3306 rental
```

## 2. Дамп (окно 2)
```bash
mkdir -p ~/rental-backups && cd ~/rental-backups
read -rs -p "rental_user password: " MYSQL_PWD; export MYSQL_PWD; echo
STAMP=$(date +%Y%m%d-%H%M)
docker run --rm -e MYSQL_PWD mysql:8.4.13 mysqldump -h host.docker.internal -P 3307 -u rental_user \
  --single-transaction --routines --triggers --events --no-tablespaces --set-gtid-purged=OFF \
  --default-character-set=utf8mb4 rental_housing | gzip -9 > rental_housing-$STAMP.sql.gz
sha256sum rental_housing-$STAMP.sql.gz > rental_housing-$STAMP.sql.gz.sha256
gzip -t rental_housing-$STAMP.sql.gz && ls -l rental_housing-$STAMP.sql.gz
```
Если `host.docker.internal` недоступен, добавить `--add-host=host.docker.internal:host-gateway`.
Снимки RDS (`rental-houssing-db-pre-*`) не удалять: они дополнительная копия.

## 3. Снимок количества строк в источнике (для сравнения)
```bash
tables=$(docker run --rm -e MYSQL_PWD mysql:8.4.13 mysql -h host.docker.internal -P 3307 -u rental_user -N -B -e "SHOW TABLES" rental_housing)
for t in $tables; do printf '%s\t%s\n' "$t" "$(docker run --rm -e MYSQL_PWD mysql:8.4.13 mysql -h host.docker.internal -P 3307 -u rental_user -N -B -e "SELECT COUNT(*) FROM \`$t\`" rental_housing)"; done > counts-source-$STAMP.tsv
```

## 4. Проверка восстановления в одноразовой локальной MySQL
```bash
export RESTORE_PWD=$(openssl rand -hex 12)
docker run -d --name rental-restore-test -e MYSQL_ROOT_PASSWORD=$RESTORE_PWD -e MYSQL_DATABASE=rental_housing -p 3399:3306 mysql:8.4.13
until docker exec rental-restore-test mysqladmin ping -uroot -p$RESTORE_PWD --silent 2>/dev/null; do sleep 3; done
sha256sum -c rental_housing-$STAMP.sql.gz.sha256
gunzip -c rental_housing-$STAMP.sql.gz | docker exec -i rental-restore-test mysql -uroot -p$RESTORE_PWD rental_housing
for t in $tables; do printf '%s\t%s\n' "$t" "$(docker exec rental-restore-test mysql -uroot -p$RESTORE_PWD -N -B -e "SELECT COUNT(*) FROM \`$t\`" rental_housing 2>/dev/null)"; done > counts-restored-$STAMP.tsv
diff counts-source-$STAMP.tsv counts-restored-$STAMP.tsv && echo "RESTORE OK: row counts identical"
```
Дополнительно (по желанию): запустить приложение локально против 127.0.0.1:3399 и выполнить `python manage.py check`
и несколько GET-запросов; миграции **не** запускать на копии без необходимости.

## 5. Очистка (удаляется только тестовый контейнер, не данные и не бэкап)
```bash
docker rm -f rental-restore-test; unset MYSQL_PWD RESTORE_PWD
```
Дамп и `.sha256` перенести на внешний носитель/зашифрованное хранилище (например, архив 7-Zip с паролем).
Критерий «копия годна»: `RESTORE OK` и совпадающая контрольная сумма. После окончания Free Plan восстановление из
дампа + код из git (`docker compose`, `seed_demo` не нужен) воспроизводит проект в любой MySQL 8.4.
