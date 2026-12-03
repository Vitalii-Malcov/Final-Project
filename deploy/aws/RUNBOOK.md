# Runbook: туннель к RDS, обновление, откат, остановка и удаление инфраструктуры

Профиль AWS CLI: `rental`, регион `eu-central-1`. Все ресурсы проекта помечены тегом `Project=rental-housing`.
Команды ниже выполняются вручную и только после отдельного решения владельца проекта: скрипты проекта
ничего в AWS (EC2, RDS, IAM, Security Groups) не создают, не меняют и не удаляют.

## 1. Локальное подключение к RDS через SSH-туннель
После отключения публичного доступа RDS доступна только из VPC, поэтому ходим через EC2.

```bash
# окно 1: туннель (локальный порт 3307 -> RDS:3306)
ssh -i ~/.ssh/rental-housing-key.pem -N -L 3307:<RDS_ENDPOINT>:3306 ubuntu@<ELASTIC_IP>

# окно 2: клиент (TLS, сертификат из репозитория)
mysql -h 127.0.0.1 -P 3307 -u rental_user -p --ssl-mode=VERIFY_CA --ssl-ca=certs/rds-ca.pem
```
Из-за проверки имени хоста при `VERIFY_IDENTITY` через туннель используйте `VERIFY_CA`.
Если домашний IP изменился, обновите правило порта 22 в SG инстанса (`authorize-security-group-ingress` / `revoke-security-group-ingress`).
PyCharm: SSH-туннель в настройках подключения к БД, хост `<RDS_ENDPOINT>`, порт 3306.

Локальный Django против RDS через туннель: `docker-compose.aws.yaml` (читает `.env.aws`, TLS не отключается).

## 2. Обновление приложения и откат (на сервере нет git)

Код доставляется архивом по SSH, рабочая директория на сервере не является git-репозиторием.

```bash
# на ПК, из корня репозитория, после коммита; версия = commit SHA
DEPLOY_HOST=ubuntu@<ELASTIC_IP> bash deploy/push.sh
```
`push.sh` упаковывает `git archive HEAD` (только закоммиченные файлы), загружает в `~/Final-Project.incoming`
и запускает оттуда `deploy.sh`. Он собирает новый образ рядом с работающим, проверяет его
(`check --deploy`, `makemigrations --check`, валидация OpenAPI, `nginx -t`), сохраняет точку отката,
переключает версию, ждёт `healthy` и проверяет HTTP/HTTPS. При сбое выполняется автоматический откат.

Откат вручную (на сервере): `bash ~/Final-Project/deploy/rollback.sh`.

**Миграции.** Откат образа НЕ откатывает MySQL. Если в новой версии есть непримённые миграции,
`deploy.sh` останавливается до любых изменений. Порядок для такого обновления:

1. Создать снимок RDS и дождаться статуса `available`
   (`aws rds create-db-snapshot --db-instance-identifier rental-houssing-db --db-snapshot-identifier rental-houssing-db-pre-<версия> --profile rental --region eu-central-1`).
2. Убедиться, что миграции обратно совместимы со старым кодом (добавление nullable-колонки или таблицы), либо принять,
   что путь назад идёт через снимок.
3. Запустить `push.sh --allow-migrations`. С этого момента автоматический откат отключён,
   `rollback.sh` откажется работать (сообщение объясняет почему).
4. Восстановление RDS из снимка и обратные миграции production автоматически НЕ выполняются: это решение человека.

## 3. Временная остановка (после защиты, данные сохраняются)

1. Решить, нужна ли остановка: остановленная RDS **автоматически запускается AWS через 7 дней**, а хранилище,
   снимки и Elastic IP продолжают расходовать кредиты.
2. Создать снимок и дождаться готовности:
   ```bash
   aws rds create-db-snapshot --db-instance-identifier rental-houssing-db --db-snapshot-identifier rental-houssing-db-stop-<дата> --profile rental --region eu-central-1
   aws rds wait db-snapshot-available --db-snapshot-identifier rental-houssing-db-stop-<дата> --profile rental --region eu-central-1
   ```
3. Остановить приложение: на сервере `docker compose --env-file .env.production -f docker-compose.ec2.yml stop`
   (НЕ `down -v`: он удалит тома, включая сертификаты Let's Encrypt).
4. Остановить RDS (если разрешено): `aws rds stop-db-instance --db-instance-identifier rental-houssing-db ...`
   Через 7 дней AWS запустит её снова: поставить напоминание и остановить повторно.
5. Остановить EC2: `aws ec2 stop-instances --instance-ids <i-...> ...` (диск gp3 16 ГБ и Elastic IP остаются и тарифицируются).

## 4. Окончательное удаление инфраструктуры

Необратимо. Только после отдельного подтверждения владельца и проверенного снимка RDS.
Основная политика `RentalHousingDeployment` содержит Deny на удаление и перекрывает любые Allow, поэтому для удаления
её нужно отвязать от `rental-deploy` вручную в консоли IAM (политики не меняются скриптами и этим runbook).

1. **Проверка необходимости**: данные нужны? Снимок есть?
2. **Снимок RDS и проверка готовности** (`wait db-snapshot-available`, статус `available`).
3. **Остановить приложение** на сервере (`stop`, не `down -v`).
4. **Остановить RDS**, если она нужна ещё какое-то время; для окончательного удаления RDS — отдельное решение (`rds:DeleteDBInstance` запрещён политикой).
5. **Получить идентификаторы ресурсов**:
   ```bash
   aws ec2 describe-instances --filters Name=tag:Project,Values=rental-housing --profile rental --region eu-central-1
   aws ec2 describe-addresses --filters Name=tag:Project,Values=rental-housing ...
   aws ec2 describe-security-groups --filters Name=tag:Project,Values=rental-housing ...
   aws ec2 describe-volumes ...
   ```
6. **Правило в SG базы**: пока в SG RDS есть правило порта 3306 с источником «SG инстанса», SG инстанса удалить нельзя
   (DependencyViolation). Удалить правило (`revoke-security-group-ingress`) **до** смены политики: у основной политики на это есть разрешение.
7. **Отвязать Elastic IP**, если он ещё привязан: `aws ec2 disassociate-address --association-id <eipassoc-...> ...`
8. **Освободить Elastic IP**: `aws ec2 release-address --allocation-id <eipalloc-...> ...`
9. **Удалить EC2**: `aws ec2 terminate-instances --instance-ids <i-...> ...`
10. **Дождаться состояния `terminated`**: `aws ec2 wait instance-terminated --instance-ids <i-...> ...`
11. **Проверить отсутствие сетевых интерфейсов, зависящих от SG**: `aws ec2 describe-network-interfaces --filters Name=group-id,Values=<sg-ec2> ...` (пусто).
12. **Удалить Security Group** инстанса только при отсутствии зависимостей: `aws ec2 delete-security-group --group-id <sg-ec2> ...`;
    при `DependencyViolation` не форсировать, а найти зависимость (п. 6, п. 11).
13. **Проверить остатки**: диски (`describe-volumes`), адреса (`describe-addresses`), снимки EC2 и RDS
    (`describe-snapshots --owner-ids self`, `describe-db-snapshots`), ключевую пару (`delete-key-pair` при необходимости).
14. **Проверить расходы**: AWS Billing, Cost Explorer и остаток кредитов. Помните, что хранилище RDS и её снимки продолжают
    стоить, пока не удалены.

Ограничение политики удаления: `iam-policy-teardown.json` разрешает остановку/терминацию/disassociate и `ec2:DeleteKeyPair`,
но **не** разрешает `ec2:ReleaseAddress` и `ec2:DeleteSecurityGroup`. Эти два шага выполняются в консоли
администратором аккаунта (или нужно отдельное решение владельца расширить политику). Политика остаётся без изменений.

## 5. Аудит прав пользователя `rental-deploy` (read-only, 2026-12-03)

Проверено чтением (`iam list-attached-user-policies`, `get-policy-version`), ничего не менялось.
К пользователю подключены `RentalHousingDeployment` (совпадает с `iam-policy.json` по действиям), `ReadOnlyAccess`,
`IAMUserChangePassword`, `SignInLocalDevelopmentAccess`.

| Вопрос | Результат |
|---|---|
| Изменение RDS | Разрешено: `rds:ModifyDBInstance` на `rental-houssing-db` без условий. Можно изменить класс, хранилище, публичность. |
| Открытие порта 3306 | Разрешено: `Authorize/RevokeSecurityGroupIngress` на SG базы без условий (источник не ограничен). |
| Смена класса EC2 | Прямо не разрешена (`ModifyInstanceAttribute` не выдан), смена типа невозможна. |
| Смена класса RDS | Возможна через `ModifyDBInstance` (см. выше). |
| CPU Credits Unlimited | Возможно: `ModifyInstanceCreditSpecification` без условия на значение (`standard`/`unlimited`) и на `Resource: *`. |
| Лишние ресурсы | `RunInstances` ограничен t3.micro, gp3 до 16 ГБ, тегом проекта; но `AllocateAddress` можно вызывать несколько раз (число адресов IAM не ограничивает). |
| Удаление | Запрещено явным Deny (terminate, release, delete SG/key/volume, delete RDS/snapshot). |
| Правила SG проекта | Можно изменять (в том числе открыть порт 22 для всех): условие только по тегу. |

Рекомендация (не применялась): для эксплуатации уже созданного сервера использовать более узкую политику
`deploy/aws/iam-policy-operations.json` (шаблон): только Describe, start/stop/reboot своего инстанса и RDS,
снимок RDS; Deny на удаление и на изменение RDS, кредитов и правил Security Group. Подключать вместо основной,
когда создание ресурсов больше не нужно. `ReadOnlyAccess` при этом можно отвязать: блок `ReadOnlyDescribe` покрывает нужные Describe.

## 6. IAM-политики: подстановка значений
Файлы `iam-policy.json`, `iam-policy-teardown.json` и `iam-policy-operations.json` в репозитории (он публичный) — шаблоны: ID аккаунта, VPC и Security Group заменены плейсхолдерами `ACCOUNT_ID`, `VPC_ID`, `RDS_SECURITY_GROUP_ID`. Перед созданием политики в IAM подставьте свои значения во временную копию (не коммитьте её):

```bash
sed -e "s/ACCOUNT_ID/$(aws sts get-caller-identity --profile rental --query Account --output text)/g" \
    -e "s/VPC_ID/<id вашего VPC>/g" -e "s/RDS_SECURITY_GROUP_ID/<id SG базы>/g" \
    deploy/aws/iam-policy.json > /tmp/iam-policy.filled.json
```
Идентификатор AMI в политике (`ami-...`) привязан к образу Ubuntu 24.04 (x86_64) от 2026-12-02; для другого образа замените его.
