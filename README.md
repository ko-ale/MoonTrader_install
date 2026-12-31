# MoonTrader_install

Форк [SlippingForest/MoonTrader_install](https://github.com/SlippingForest/MoonTrader_install). Установщик Linux основан на [версии 42af79d](https://github.com/SlippingForest/MoonTrader_install/blob/42af79d8ee669d6710ee0400e9c9f58a04d20955/Linux/install.sh). В этой ветке изменены установка, обслуживание, мониторинг и тесты Linux. Windows Server и macOS сохранены.

[Linux по-русски](Linux/README.md) · [Linux in English](Linux/README_EN.md) · [Тесты](Linux/tests/REVIEW.md)

Для Ubuntu 24.04 доступны два сценария Termius, Core и Duo. Оба используют общий Guardian из конкретного коммита. На пустой машине установка меняет политику автоматических обновлений и запрашивает перезагрузку. Для совместимых существующих установок предусмотрено отдельное обновление Guardian.

Сначала проверьте код и протестируйте его на отдельном VPS без торговых ключей. Не запускайте старую команду установки из master для обслуживания этой версии.
