# MoonTrader_install

Ветка `master` этого форка содержит установщик MoonTrader и Guardian для выделенного Linux-сервера. Исходный проект [SlippingForest/MoonTrader_install](https://github.com/SlippingForest/MoonTrader_install) переведён автором в архив. Изменения этого форка относятся к каталогу Linux. Скрипты Windows Server и macOS оставлены без изменений.

[Инструкция для Linux](Linux/README.md) · [English guide](Linux/README_EN.md) · [Проверка изменений](Linux/tests/REVIEW.md)

Для новой установки нужны доступ по SSH-ключу, права root, рабочий systemd и возможность открыть второе SSH-соединение для проверки. Перед изменением порта проверь облачный firewall и доступ к консоли провайдера.

```bash
sudo su
wget -O - https://raw.githubusercontent.com/ko-ale/MoonTrader_install/master/Linux/install.sh | bash <(cat) </dev/tty
```

Команда выполняет текущую версию из изменяемой ветки с правами root. Проверь код перед запуском. Для первого прогона используй отдельный VPS без торговых ключей.
