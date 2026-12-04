# Настройка через AWS Console (немецкий интерфейс): Session Manager, политики, Budgets

Статус: **ничего из этого ещё не применено**. Выполняет администратор (root или админ-пользователь):
у `rental-deploy` нет прав на IAM, SSM-регистрацию и Budgets. Регион везде: **Europa (Frankfurt) eu-central-1**.
Названия кнопок могут слегка отличаться от версии к версии консоли. Плейсхолдеры: `ACCOUNT_ID` (12 цифр,
в меню справа вверху), `INSTANCE_ID` (EC2 → Instances), `EMAIL`.
Ничего ниже не требует платных ресурсов: без S3, NAT, VPC-эндпоинтов, KMS и журналирования сессий.

> Порядок важен. Существующий SSH (порт 22 в Security Group) **не закрывать**, пока шаги 1-7 не пройдены и
> хотя бы одно настоящее обновление не прошло через SSM.

## 1. IAM-роль для EC2
1. IAM → **Rollen** → **Rolle erstellen**.
2. Vertrauenswürdiger Entitätstyp: **AWS-Service**; Anwendungsfall: **EC2** → **Weiter**.
3. Im Suchfeld `AmazonSSMManagedInstanceCore` → Haken setzen → **Weiter**.
4. Rollenname: `rental-ec2-ssm` → **Rolle erstellen**.
   Для сценария EC2 консоль сама создаёт **Instance Profile** с тем же именем (отдельного шага нет).

## 2. Роль к работающему EC2 (без перезапуска и простоя)
EC2 → **Instances** → инстанс выбрать → **Aktionen** → **Sicherheit** → **IAM-Rolle ändern** →
`rental-ec2-ssm` → **IAM-Rolle aktualisieren**.

## 3. Проверка регистрации агента (SSM Agent на Ubuntu 24.04 уже установлен и активен)
Systems Manager → **Fleet Manager** (или **Verwaltete Knoten**): через 1-5 минут инстанс должен появиться.
Если нет: `ssh ... 'sudo snap restart amazon-ssm-agent'` (однократно, приложение не затрагивается).
Метаданные EC2 уже требуют IMDSv2; агент это поддерживает.

## 4. Минимальные права на Session Manager (customer managed policy: бесплатно)
Inline-политики пользователя ограничены 2048 символами суммарно, поэтому используем управляемые политики.
1. IAM → **Richtlinien** → **Richtlinie erstellen** → вкладка **JSON**.
2. Вставить `deploy/aws/iam-policy-ssm-access.json`, заменить `ACCOUNT_ID` и `INSTANCE_ID` → **Weiter**.
3. Name: `RentalSsmAccess` → **Richtlinie erstellen**.
4. IAM → **Benutzer** → `rental-deploy` → **Berechtigungen** → **Berechtigungen hinzufügen** →
   **Richtlinien direkt anhängen** → `RentalSsmAccess` → hinzufügen.
Политика разрешает `StartSession` только на этот инстанс и только документ `AWS-StartSSHSession`
(обычный shell и port forwarding другим документам не разрешены), `Terminate/ResumeSession` только
для своих сессий. Проверено симулятором IAM: чужой инстанс и другие документы получают implicitDeny.

## 5. Session Manager Plugin для Windows (бесплатный)
1. Скачать: https://s3.amazonaws.com/session-manager-downloads/plugin/latest/windows/SessionManagerPluginSetup.exe
2. Установить (Weiter → Installieren), **открыть новое окно терминала**.
3. Проверка: `session-manager-plugin --version` и `aws --version`.

## 6. SSH ProxyCommand (`~/.ssh/config`, Git Bash)
```
Host rental
  HostName INSTANCE_ID
  User ubuntu
  IdentityFile ~/.ssh/rental-housing-key.pem
  ProxyCommand aws ssm start-session --profile rental --region eu-central-1 --target %h --document-name AWS-StartSSHSession --parameters portNumber=%p
```
Ключ .pem остаётся нужным: SSM только заменяет сетевой путь, аутентификация SSH прежняя.

## 7. Проверки (SSH в Security Group пока открыт)
1. `ssh -o BatchMode=yes rental 'echo via-ssm; hostname'` должно работать. Что путь идёт именно через SSM:
   Systems Manager → **Session Manager** → **Sitzungsverlauf** показывает сессию `AWS-StartSSHSession`.
   Порт 22 при этом ещё открыт, поэтому не считайте проверку чистой, пока не увидите сессию в истории.
2. Туннель к RDS через SSM: `ssh -N -L 3307:<RDS_ENDPOINT>:3306 rental`, в другом окне
   `mysql -h 127.0.0.1 -P 3307 -u rental_user -p`. (Прямой туннель по IP уже проверен 2026-12-04: MySQL отвечает.)
3. `deploy/push.sh` использует только `ssh` и `tar`, поэтому `DEPLOY_HOST=rental bash deploy/push.sh`
   работает без изменений. **Не запускайте его только ради проверки**: проверьте на ближайшем настоящем
   обновлении (скрипт сам откатится при сбое).
4. Только после успешного обновления через SSM и повторной проверки на следующий день:
   EC2 → **Sicherheitsgruppen** → `rental-housing-ec2-sg` → **Regeln für eingehenden Datenverkehr bearbeiten**
   → правило SSH (22) удалить. Порты 80/443/3306 не трогать. Откат: добавить правило 22 для вашего IP /32.

## 8. Защита от лишних ресурсов (customer managed policy)
1. IAM → **Richtlinien** → **Richtlinie erstellen** → **JSON** → вставить `deploy/aws/iam-policy-cost-guardrails.json`
   → имя `RentalCostGuardrails`.
2. Привязать к `rental-deploy` (как в шаге 4). Лучше после успешного шага 7.
Что она делает для пользователя `rental-deploy` (явный Deny, имеет приоритет над любым Allow):
- нельзя создать EC2/Launch Template/Auto Scaling, RDS (создание, реплика, восстановление), Elastic IP, NAT Gateway, VPC-эндпоинт, Transit Gateway, VPN, балансировщик;
- нельзя менять тип/атрибуты EC2, `ModifyInstanceCreditSpecification` (Unlimited), размер/создание томов, `ModifyDBInstance` (класс, диск, Multi-AZ);
- нельзя создать KMS-ключ, S3-бакет, секрет, лог-группу, CloudWatch-алармы/дашборды, включить detailed monitoring, купить Reserved Instances/Savings Plans;
- нельзя вызывать Cost Explorer (`ce:*`, каждый запрос стоит 0,01 USD), `support:*`, `organizations:*`;
- нельзя удалять RDS, снимки, тома, EC2, Elastic IP.
Оговорки:
- `rds:ModifyDBInstance` закрыт целиком: смена пароля мастера, окна обслуживания и т.п. теперь делает админ (временно отвязав политику).
- Действия, которых нет в политике (например, новые типы ресурсов), она не блокирует. Это список, а не «белый список».
- **Переход на Paid Plan:** действие `freetier:UpgradeAccountPlan` существует и запрещено, но это защищает
  только пользователя `rental-deploy`. Ограничения IAM-пользователя **не действуют на root** и на других
  админов; AWS не позволяет запретить апгрейд плана для root. Реальная защита: не входить как root без
  необходимости, не нажимать «Upgrade», включить MFA на root и следить за Budgets.
- Имена действий проверены по моделям API (botocore) и по Service Authorization Reference (freetier); симулятор IAM
  имена не проверяет, поэтому после создания политики в консоли редактор JSON покажет предупреждения.

## 9. Budgets (только e-mail, без Actions и Reports)
Первые два бюджета аккаунта бесплатны. Создавать ровно два. Billing und Kostenverwaltung → **Budgets** →
**Budget erstellen** → **Budget anpassen (erweitert)** → **Kostenbudget**.
Budget 1 `rental-cash-any-charge` (реальные деньги): Zeitraum Monatlich, Fester Betrag **0,01 USD**,
все типы затрат включены (в т.ч. **Gutschriften**, чтобы кредиты вычитались). Alert: **Tatsächlich**,
**Absoluter Wert**, größer als **0,01**, E-Mail-Empfänger.
Budget 2 `rental-credit-consumption` (расход кредитов): Monatlich, Fester Betrag **35 USD**, в типах затрат
**снять** Haken у **Gutschriften** и **Rückerstattungen** (считается валовое потребление). Пять alerts,
все Absoluter Wert: Tatsächlich > **10**, **20**, **30**, **40** и **Prognostiziert** > **35**.
**Aktionen** и **Budgetberichte** не добавлять. Значения в `deploy/aws/budgets/*.json` — те же параметры
(схема проверена по модели API; для CLI: `aws budgets create-budget`, вызывает админ).
Ограничения: Budgets не показывают остаток кредитов и дату окончания Free Plan, данные обновляются раз в ~8-12 часов,
прогноз может не работать, пока не накоплена история. Остаток кредитов: `bash deploy/aws/credits.sh`
(бесплатный Free Tier API) или Billing → **Gutschriften**; дата окончания 2027-03-28: напоминание в календаре.
