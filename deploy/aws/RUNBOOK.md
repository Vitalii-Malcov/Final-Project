# Runbook: SSH-туннель к RDS и остановка инфраструктуры

Профиль AWS CLI: `rental`, регион `eu-central-1`. Все ресурсы проекта помечены тегом `Project=rental-housing`.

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

## 2. Остановка после защиты проекта
Порядок. Ничего из этого не удаляет данные БД.

1. Сделать снимок: `aws rds create-db-snapshot --db-instance-identifier rental-houssing-db --db-snapshot-identifier rental-houssing-db-final --profile rental --region eu-central-1`
2. Остановить RDS: `aws rds stop-db-instance --db-instance-identifier rental-houssing-db ...` (AWS сама запустит её через 7 дней, поэтому проверять или удалить позже вручную).
3. В консоли IAM отвязать от `rental-deploy` основную политику и привязать `deploy/aws/iam-policy-teardown.json` (основная содержит Deny на удаление, и он перекрывает разрешения).
4. Остановить и удалить EC2 и освободить EIP:
```bash
aws ec2 terminate-instances --instance-ids <i-...> --profile rental --region eu-central-1
aws ec2 disassociate-address --association-id <eipassoc-...> ...
aws ec2 release-address --allocation-id <eipalloc-...> ...
aws ec2 delete-security-group --group-id <sg-ec2> ...
aws ec2 delete-key-pair --key-name rental-housing-key ...
```
5. Проверить, что осталось: `aws ec2 describe-addresses`, `describe-instances`, `describe-volumes` (пусто). Затем отвязать teardown-политику.

Стоимость остановленных ресурсов: у RDS продолжают тарифицироваться хранилище и снимки, у остановленного EC2 диск и EIP. Освобождайте EIP, пока он не нужен.

## 3. IAM-политики: подстановка значений
Файлы `iam-policy.json` и `iam-policy-teardown.json` в репозитории (он публичный) — шаблоны: ID аккаунта, VPC и Security Group заменены плейсхолдерами `ACCOUNT_ID`, `VPC_ID`, `RDS_SECURITY_GROUP_ID`. Перед созданием политики в IAM подставьте свои значения во временную копию (не коммитьте её):

```bash
sed -e "s/ACCOUNT_ID/$(aws sts get-caller-identity --profile rental --query Account --output text)/g"     -e "s/VPC_ID/<id вашего VPC>/g" -e "s/RDS_SECURITY_GROUP_ID/<id SG базы>/g"     deploy/aws/iam-policy.json > /tmp/iam-policy.filled.json
```
Идентификатор AMI в политике (`ami-...`) привязан к образу Ubuntu 24.04 от 2026-12-02; для другого образа замените его.
