# MoonTrader_install

Форк [SlippingForest/MoonTrader_install](https://github.com/SlippingForest/MoonTrader_install). Для Linux используется Bash-установщик на основе [оригинала 42af79d](https://github.com/SlippingForest/MoonTrader_install/blob/42af79d8ee669d6710ee0400e9c9f58a04d20955/Linux/install.sh). Guardian и мониторинг процессов взяты из этого форка. Изменения не затрагивают Windows Server и macOS.

[Linux по-русски](Linux/README.md) · [Linux in English](Linux/README_EN.md) · [Тесты](Linux/tests/REVIEW.md)

Для первого прогона используй отдельный подготовленный VPS без торговых ключей. Проверь код перед запуском. Команда выполняет текущую версию ветки master с правами root.

```bash
sudo su
wget -O - https://raw.githubusercontent.com/ko-ale/MoonTrader_install/master/Linux/install.sh | bash <(cat) </dev/tty
```

По умолчанию выбран MTCore с Guardian. Первый запуск вручную командой `MoonTrader`. Настрой SSH и сетевые правила отдельно до установки. Установщик не удаляет предыдущую установку. Для обновления только Guardian в совместимом форке есть отдельный [режим обслуживания](Linux/README.md#обслуживание).
