#!/bin/bash
# Based on SlippingForest/MoonTrader_install 42af79d, Linux only.
# Keep the stream as one command: do not run a truncated download.
{
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
unset BASH_ENV ENV CDPATH TMUX TMUX_TMPDIR
umask 022

declare -A tips=(
    ["h_check_os_valid"]='{"en":"Current operating system","ua":"Поточна операційна система","ru":"Текущая операционная система","es":"Sistema operativo actual"}'
    ["h_check_os_wrong"]='{"en":"This script only supports Ubuntu20+ operating systems","ua":"Цей скрипт підтримує тільки операційні системи Ubuntu20+","ru":"Этот скрипт поддерживает только операционные системы Ubuntu20+","es":"Este script solo es compatible con los sistemas operativos Ubuntu20+"}'
    ["h_check_arch_wrong"]='{"en":"This script only supports AMD64 and ARM architectures","ua":"Цей скрипт підтримує тільки архітектури AMD64 і ARM","ru":"Этот скрипт поддерживает только архитектуры AMD64 и ARM","es":"Este script solo es compatible con las arquitecturas AMD64 y ARM"}'
    ["h_check_arch_valid"]='{"en":"Current architecture","ua":"Поточна архітектура","ru":"Текущая архитектура","es":"Arquitectura actual"}'

    ["h_check_root_wrong"]='{"en":"Installation as root required. Run sudo su","ua":"Цей скрипт має бути виконаний від імені користувача root","ru":"Этот скрипт должен выполнятся от пользователя root","es":"Este script debe ejecutarse como root"}'

    ["h_exit"]='{"en":"Installation canceled.","ua":"Встановлення скасовано.","ru":"Установка отменена.","es":"Instalación cancelada."}'

    # log messages
    ["h_msg_info"]='{"en":"Info","ua":"Інформація","ru":"Информация","es":"Info"}'
    ["h_msg_warning"]='{"en":"Warning","ua":"Попередження","ru":"Предупреждение","es":"Advertencia"}'
    ["h_msg_error"]='{"en":"Script stopped with an Error","ua":"Скрипт зупинено з Помилкою","ru":"Скрипт остановлен с Ошибкой","es":"Script detenido con un Error"}'

    ["h_msg_start"]='{"en":"Start","ua":"Запуск","ru":"Запуск","es":"Inicio"}'
    ["h_msg_success"]='{"en":"Success","ua":"Успіх","ru":"Успех","es":"Éxito"}'

    ["h_msg_example"]='{"en":"Example","ua":"Приклад","ru":"Пример","es":"Ejemplo"}'
    ["h_msg_hint"]='{"en":"Hint","ua":"Підказка","ru":"Подсказка","es":"Sugerencia"}'
    ["h_msg_select"]='{"en":"Select","ua":"Вибір","ru":"Выбор","es":"Seleccionar"}'

    # setup messages
    ["h_setup_install_option_automatic"]='{"en":"Automatic installation","ua":"Автоматичне встановлення","ru":"Автоматическая установка","es":"Instalación automática"}'
    ["h_setup_install_option_custom"]='{"en":"Custom installation","ua":"Користувацьке встановлення","ru":"Пользовательская установка","es":"Instalación personalizada"}'
    ["h_setup_install_text"]='{"en":"Select installation option","ua":"Оберіть варіант встановлення","ru":"Выберите вариант установки","es":"Seleccione una opción de instalación"}'
    ["h_setup_install_tips"]='{"en":"Use numbers to toggle, Enter to confirm, Q to exit.","ua":"Використовуйте цифри для перемикання, Enter для підтвердження, Q для виходу.","ru":"Используйте цифры для переключения, Enter для подтверждения, Q для выхода.","es":"Use números para alternar, Enter para confirmar, Q para salir."}'
    ["h_setup_custom_title"]='{"en": "Custom installation setup:","ua": "Налаштування користувацького встановлення:","ru": "Настройка пользовательской установки:","es": "Configuración de instalación personalizada:"}'

    # select messages
    ["h_select_installation_title"]='{"en":"Choose an installation option","ua":"Оберіть варіант встановлення","ru":"Выберите вариант установки","es":"Elija una opción de instalación"}'
    ["h_select_installation_dropbox"]='{"en":"Installation using https://www.dropbox.com/","ua":"Встановлення за допомогою https://www.dropbox.com/","ru":"Установка с использованием https://www.dropbox.com/","es":"Instalación usando https://www.dropbox.com/"}'
    ["h_select_installation_dropbox_link"]='{"en":"Insert link","ua":"Вставте посилання","ru":"Вставьте ссылку","es":"Insertar enlace"}'
    ["h_select_installation_dropbox_link_wrong"]='{"en":"Invalid link, please try again","ua":"Невірне посилання, спробуйте ще раз","ru":"Неправильная ссылка, попробуйте еще раз","es":"Enlace no válido, por favor inténtelo de nuevo"}'
    ["h_select_installation_type"]='{"en":"Selected installation type","ua":"Вибраний тип встановлення","ru":"Выбранный тип установки","es":"Tipo de instalación seleccionado"}'
    ["h_select_installation_link"]='{"en":"Link to installation archive","ua":"Посилання на інсталяційний архів","ru":"Ссылка на установочный архив","es":"Enlace al archivo de instalación"}'

    # setup message for all
    ["h_setup_start"]='{"en":"Setting up:","ua":"Налаштування:","ru":"Настройка:","es":"Configuración:"}'
    ["h_setup_complete"]='{"en":"Setup completed successfully:","ua":"Налаштування успішно завершено:","ru":"Настройка успешно завершена:","es":"Configuración completada con éxito:"}'
    ["h_setup_already"]='{"en":"Already set up:","ua":"Вже налаштовано:","ru":"Уже настроено:","es":"Ya configurado:"}'
    ["h_setup_error"]='{"en":"Setup failed with an error:","ua":"Налаштування завершилось з помилкою:","ru":"Настройка завершилась с ошибкой:","es":"La configuración falló con un error:"}'

    ["h_install_packages_title"]='{"en":"Installing necessary packages and dependencies","ua":"Встановлення необхідних пакетів та залежностей","ru":"Установка необходимых пакетов и зависимостей","es":"Instalando paquetes y dependencias necesarios"}'
    ["h_install_packages_start"]='{"en":"Installation","ua":"Встановлення","ru":"Установка","es":"Instalación"}'
    ["h_install_packages_complete"]='{"en":"Installation successful","ua":"Встановлення успішне","ru":"Установка успешна","es":"Instalación exitosa"}'
    ["h_install_packages_already"]='{"en":"Already installed","ua":"Вже встановлено","ru":"Уже установлено","es":"Ya instalado"}'
    ["h_install_packages_configure_start"]='{"en":"Configuring","ua":"Налаштування","ru":"Настройка","es":"Configuración"}'

    ["h_install_packages_configure_complete"]='{"en":"Configuration completed","ua":"Налаштування завершено","ru":"Настройка завершена","es":"Configuración completada"}'

    ["h_create_mt_folder_title"]='{"en":"Creating a directory for installing MoonTrader","ua":"Створення каталогу для встановлення MoonTrader","ru":"Создание каталога для установки MoonTrader","es":"Creando un directorio para instalar MoonTrader"}'
    ["h_create_mt_folder_already_exist"]='{"en":"Directory for installing MoonTrader already exists","ua":"Каталог для встановлення MoonTrader вже існує","ru":"Каталог для установки MoonTrader уже существует","es":"El directorio para instalar MoonTrader ya existe"}'
    ["h_create_mt_folder_new"]='{"en":"Enter a new name for the directory","ua":"Введіть нову назву для каталогу","ru":"Введите новое имя для каталога","es":"Ingrese un nuevo nombre para el directorio"}'
    ["h_create_mt_folder_install"]='{"en":"MoonTrader installation directory","ua":"Каталог встановлення MoonTrader","ru":"Установочный каталог MoonTrader","es":"Directorio de instalación de MoonTrader"}'

    ["h_remove_packages_title"]='{"en":"Removing unnecessary packages and dependencies","ua":"Видалення непотрібних пакетів та залежностей","ru":"Удаление ненужных пакетов и зависимостей","es":"Eliminando paquetes y dependencias innecesarios"}'
    ["h_remove_packages_start"]='{"en":"Removing","ua":"Видалення","ru":"Удаление","es":"Eliminando"}'
    ["h_remove_packages_complete"]='{"en":"Successfully removed","ua":"Успішно видалено","ru":"Успешно удалено","es":"Eliminado exitosamente"}'
    ["h_remove_packages_already"]='{"en":"Already removed","ua":"Вже видалено","ru":"Уже удалено","es":"Ya ha sido eliminado"}'

    ["h_update_packages_title"]='{"en":"Updating packages and dependencies","ua":"Оновлення пакетів та залежностей","ru":"Обновление пакетов и зависимостей","es":"Actualizando paquetes y dependencias"}'
    ["h_update_packages_complete"]='{"en":"Packages and dependencies update completed","ua":"Оновлення пакетів та залежностей завершено","ru":"Обновление пакетов и зависимостей завершено","es":"Actualización de paquetes y dependencias completada"}'

    ["h_setup_firewall_execute"]='{"en":"Setting up the firewall","ua":"Налаштування брандмауера","ru":"Настройка брандмауэра","es":"Configuración del firewall"}'
    ["h_setup_firewall_complete"]='{"en":"The firewall is configured, allowed","ua":"Брандмауер налаштован, дозволено","ru":"Брандмауэр настроен, разрешено","es":"El firewall está configurado, permitido"}'
    ["h_setup_firewall_already"]='{"en":"Firewall is already configured, allowed","ua":"Брандмауер вже налаштовано, дозволено","ru":"Брандмауэр уже настроен, разрешено","es":"El firewall ya está configurado, permitido"}'

    ["h_install_title"]='{"en":"Installing MoonTrader trading terminal core","ua":"Встановлення ядра торгового терміналу MoonTrader","ru":"Установка ядра торгового терминала MoonTrader","es":"Instalando núcleo del terminal de trading de MoonTrader"}'
    ["h_install_mt_execute"]='{"en":"Downloading, unpacking and installing the MoonTrader trading terminal core...","ua":"Завантаження, розпакування та встановлення ядра торгового терміналу MoonTrader...","ru":"Загрузка, распаковка и установка ядра торгового терминала MoonTrader...","es":"Descargando, descomprimiendo e instalando el núcleo del terminal de trading de MoonTrader..."}'
    ["h_install_mt_complete"]='{"en":"Install, creation of startup script and quick launch link completed","ua":"Встановлення, створення скрипту запуску та посилання швидкого запуску завершено","ru":"Установка, создание скрипта запуска и ccылки быстрого запуска завершены","es":"Instalación, creación de script de inicio y enlace de inicio rápido completados"}'

    ["h_complete_install_title"]='{"en":"All installation operations completed successfully","ua":"Всі операції встановлення успішно завершені","ru":"Все операции установки успешно завершены","es":"Todas las operaciones de instalación se han completado correctamente"}'
    ["h_complete_install_warning"]='{"en":"Make sure to use tmux/screen to run the MoonTrader trading terminal in the background, otherwise, after disconnecting from SSH, the MTCore will also be forcibly closed.","ua":"Переконайтеся, що ви використовуєте tmux/screen для запуску торгового терміналу MoonTrader в фоновому режимі, інакше після відключення від SSH - MTCore також буде примусово закрито.","ru":"Убедитесь, что вы используете tmux/screen для запуска торгового терминала MoonTrader в фоновом режиме, иначе после отключения от SSH - MTCore также будет принудительно закрыт.","es":"Asegúrese de usar tmux/screen para ejecutar el terminal de trading de MoonTrader en segundo plano, de lo contrario, después de desconectarse de SSH, MTCore también se cerrará forzosamente."}'

    ["h_complete_install_info"]='{"en":"Full installation information","ua":"Повна інформація про встановлення","ru":"Полная информация об установке","es":"Información completa de instalación"}'
    ["h_complete_install_os"]='{"en":"Operating system","ua":"Операційна система","ru":"Операционная система","es":"Sistema operativo"}'
    ["h_complete_install_user"]='{"en":"User for whom the installation was performed","ua":"Користувач, для якого проведено встановлення","ru":"Пользователь, для которого произведена установка","es":"Usuario para quien se realizó la instalación"}'
    ["h_complete_install_dir"]='{"en":"MoonTrader is installed in the directory","ua":"MoonTrader встановлено в каталог","ru":"MoonTrader установлен в каталог","es":"MoonTrader se ha instalado en el directorio"}'
    ["h_complete_install_fail2ban"]='{"en":"Protection against password guessing has been set up based on Fail2Ban","ua":"Налаштован захист від перебору паролів на основі Fail2Ban","ru":"Настроена защита от перебора паролей на основе Fail2Ban","es":"Se ha configurado la protección contra adivinanza de contraseñas basada en Fail2Ban"}'
    ["h_complete_install_start"]='{"en":"Command to start","ua":"Команда для запуску","ru":"Команда для запуска","es":"Comando para iniciar"}'
    ["h_complete_install_reboot"]='{"en":"Press any key to apply all settings, the server will be restarted.","ua":"Для застосування всіх налаштувань натисніть будь-яку клавішу, сервер буде перезавантажено.","ru":"Для применения всех настроек нажмите любую клавишу, сервер будет перезагружен.","es":"Presione cualquier tecla para aplicar todas las configuraciones, el servidor se reiniciará."}'
    ["h_complete_install_firewall"]='{"en":"Firewall enabled, allowed","ua":"Брандмауер увімкнено, дозволено","ru":"Брандмауэр включен, разрешено","es":"Firewall habilitado, permitido"}'

    # services message
    ["h_service_enable_error"]='{"en":"Failed to enable service","ua":"Не вдалося увімкнути службу","ru":"Не удалось включить службу","es":"Error al habilitar servicio"}'
    ["h_service_restart_error"]='{"en":"Failed to restart service","ua":"Не вдалося перезапустити службу","ru":"Не удалось перезапустить службу","es":"Error al reiniciar servicio"}'

    # Enhanced error messages for better debugging
    ["h_get_user_error"]='{"en":"Could not determine default user","ua":"Не вдалося визначити користувача за замовчуванням","ru":"Не удалось определить пользователя по умолчанию","es":"No se pudo determinar el usuario predeterminado"}'
    ["h_package_install_error"]='{"en":"Failed to install package","ua":"Не вдалося встановити пакет","ru":"Не удалось установить пакет","es":"Error al instalar el paquete"}'
    ["h_package_remove_error"]='{"en":"Failed to remove package","ua":"Не вдалося видалити пакет","ru":"Не удалось удалить пакет","es":"Error al eliminar el paquete"}'
    ["h_update_packages_error"]='{"en":"Failed to update packages","ua":"Не вдалося оновити пакети","ru":"Не удалось обновить пакеты","es":"Error al actualizar paquetes"}'
    ["h_firewall_rule_error"]='{"en":"Failed to apply firewall rule","ua":"Не вдалося застосувати правило брандмауера","ru":"Не удалось применить правило брандмауэра","es":"Error al aplicar regla de firewall"}'
    ["h_download_error"]='{"en":"Failed to download file","ua":"Не вдалося завантажити файл","ru":"Не удалось загрузить файл","es":"Error al descargar archivo"}'
    ["h_extract_error"]='{"en":"Failed to extract archive","ua":"Не вдалося розпакувати архів","ru":"Не удалось извлечь архив","es":"Error al extraer archivo"}'
    ["h_chown_error"]='{"en":"Failed to change file ownership","ua":"Не вдалося змінити власника файлу","ru":"Не удалось изменить владельца файла","es":"Error al cambiar propietario del archivo"}'
    ["h_get_mt_official_link_error"]='{"en":"Unsupported CPU architecture for official download","ua":"Непідтримувана архітектура процесора для офіційного завантаження","ru":"Неподдерживаемая архитектура процессора для официальной загрузки","es":"Arquitectura de CPU no compatible para descarga oficial"}'
    ["h_get_mt_link_error"]='{"en":"Invalid archive source specified","ua":"Вказано недійсне джерело архіву","ru":"Указан недействительный источник архива","es":"Fuente de archivo no válida especificada"}'
    ["h_link_not_reachable"]='{"en":"Link not accessible","ua":"Посилання недоступне","ru":"Ссылка недоступна","es":"Enlace no accesible"}'
    ["h_remote_file_not_found"]='{"en":"Remote file not found","ua":"Віддалений файл не знайдено","ru":"Удаленный файл не найден","es":"Archivo remoto no encontrado"}'
)

# Global variables
declare SCRIPT_LANG=""
declare OS_NAME=""
declare CPU_ARCH=""
declare DEFAULT_USER=""
declare DEFAULT_USER_DIRECTORY=""
declare INSTALL_OPTION=""
declare SETUP_CUSTOM_LINK=""
declare SETUP_TIME=""
declare SETUP_FAIL2BAN=""
declare SETUP_MT_GUARDIAN=""
declare SETUP_MT_LINK=""

MT_MODE=core
MT_SOURCE=https://raw.githubusercontent.com/ko-ale/MoonTrader_install/master/Linux
MT_LIB=/usr/local/lib/moontrader
MT_ETC=/etc/moontrader
MT_COMMAND=/usr/local/bin/MoonTrader
MT_SYSTEMD=/etc/systemd/system
MT_FAIL2BAN=/etc/fail2ban

# Function to select language
select_language() {
    local selected_lang=1
    local lang_list=("English" "Русский" "Українська" "Español")

    declare -A messages=(
        ["en"]="Select script language"
        ["ru"]="Выберите язык скрипта"
        ["ua"]="Виберіть мову скрипта"
        ["es"]="Seleccione el idioma del script"
    )

    SCRIPT_LANG="en"

    while true; do
        clear
        log select "${messages[$SCRIPT_LANG]}"
        echo
        for i in "${!lang_list[@]}"; do
            if [[ $selected_lang -eq $((i + 1)) ]]; then
                echo "$((i + 1))) [✔] ${lang_list[$i]}"
            else
                echo "$((i + 1))) [ ] ${lang_list[$i]}"
            fi
        done
        echo
        log select "$(extract_tips "h_setup_install_tips")"
        read -r -n 1 input || exit 1
        case $input in
        [1-4])
            selected_lang=$input
            if [[ $selected_lang -eq 1 ]]; then
                SCRIPT_LANG="en"
            elif [[ $selected_lang -eq 2 ]]; then
                SCRIPT_LANG="ru"
            elif [[ $selected_lang -eq 3 ]]; then
                SCRIPT_LANG="ua"
            elif [[ $selected_lang -eq 4 ]]; then
                SCRIPT_LANG="es"
            fi
            ;;
        "") break ;;
        [Qq]) echo && log info "$(extract_tips "h_exit")" && exit 0 ;;
        esac
    done
}

# Function to extract tips for the current language
function extract_tips() {
    local var_name="$1"

    # Default to English if language not set
    if [ -z "$SCRIPT_LANG" ]; then
        SCRIPT_LANG="en"
    fi

    # Extract hint for the variable in the specified language
    local hint
    hint=$(echo "${tips[$var_name]}" | awk -F'"' -v l="$SCRIPT_LANG" '{for(i=2;i<=NF;i+=4)if($i==l)print $(i+2)}')

    # Print hint if not empty
    if [ -n "$hint" ]; then
        echo "$hint"
    else
        echo "Hint not found for variable $var_name in language $SCRIPT_LANG"
    fi
}

# Logging functions
function log {
    local message_type="$1"
    local message="$2"

    # Basic ANSI colors
    local color_info="\e[1;34m"      # Bold Blue
    local color_warning="\e[1;33m"   # Bold Yellow
    local color_error="\e[1;31m"     # Bold Red
    local color_execution="\e[1;35m" # Bold Purple
    local color_success="\e[1;32m"   # Bold Green
    local color_example="\e[37m"     # Light Gray
    local color_hint="\e[36m"        # Cyan
    local color_select="\e[1;32m"    # Bold Green
    local color_reset="\e[0m"        # Reset

    case $message_type in
    "execution")
        echo -e "${color_execution}[$(extract_tips "h_msg_start")] $message${color_reset}" >&2
        ;;
    "success")
        echo -e "${color_success}[$(extract_tips "h_msg_success")] $message${color_reset}" >&2
        ;;
    "info")
        echo -e "${color_info}[$(extract_tips "h_msg_info")] $message${color_reset}" >&2
        ;;
    "warning")
        echo -e "${color_warning}[$(extract_tips "h_msg_warning")] $message${color_reset}" >&2
        ;;
    "error")
        echo -e "${color_error}[$(extract_tips "h_msg_error")] $message${color_reset}" >&2
        exit 1
        ;;
    "example")
        echo -e "${color_example}[$(extract_tips "h_msg_example")] $message${color_reset}" >&2
        ;;
    "hint")
        echo -e "${color_hint}[$(extract_tips "h_msg_hint")] $message${color_reset}" >&2
        ;;
    "select")
        echo -e "${color_select}>>> $message${color_reset}" >&2
        ;;
    "title")
        local color_title="\e[1;36m" # Bold cyan
        local color_reset_title="\e[0m"
        local columns
        columns=$(tput cols 2>/dev/null || echo 80)
        local separator
        separator=$(printf '%*s' "$columns" '' | tr ' ' '=')
        echo -e "${color_title}${separator}${color_reset_title}" >&2

        # Calculate padding for centered text
        local text_length=${#message}
        local padding=$(((columns - text_length) / 2))
        local spaces
        spaces=$(printf '%*s' "$padding" '')

        # Print centered text with colors using echo -e instead of printf
        echo -e "${spaces}${color_title}${message}${color_reset_title}" >&2
        echo -e "${color_title}${separator}${color_reset_title}" >&2
        ;;
    esac
}

# Operating system check function with enhanced error handling
function check_os() {
    if [ -f /etc/os-release ]; then
        # shellcheck disable=SC1091
        if ! source /etc/os-release 2>/dev/null; then
            log error "Failed to read /etc/os-release"
            return 1
        fi

        if [ "$ID" = "ubuntu" ]; then
            case "$VERSION_ID" in
            "20.04") OS_NAME="Ubuntu 20.04" ;;
            "22.04") OS_NAME="Ubuntu 22.04" ;;
            "24.04") OS_NAME="Ubuntu 24.04" ;;
            *)
                log error "$(extract_tips "h_check_os_wrong"): Ubuntu $VERSION_ID not supported"
                return 1
                ;;
            esac
        elif [ "$ID" = "debian" ]; then
            case "$VERSION_ID" in
            "12") OS_NAME="Debian 12" ;;
            *)
                log error "$(extract_tips "h_check_os_wrong"): Debian $VERSION_ID not supported"
                return 1
                ;;
            esac
        else
            log error "Unsupported OS $ID"
        fi
    else
        log error "/etc/os-release not found - cannot determine OS"
        return 1
    fi
    return 0
}

# Architecture check function
function check_arch() {
    local arch
    arch=$(uname -m)
    case "$arch" in
    "x86_64") CPU_ARCH="AMD64" ;;
    "aarch64") CPU_ARCH="ARM" ;;
    *)
        log error "$(extract_tips "h_check_arch_wrong"): $arch"
        return 1
        ;;
    esac
    return 0
}

# Root check function
function check_root() {
    if [ "$(id -u)" != "0" ]; then
        log error "$(extract_tips "h_check_root_wrong")"
        return 1
    fi
    return 0
}

# Enhanced user detection function

function get_user() {
    # Never pick another account from the last-login history.
    DEFAULT_USER=${SUDO_USER:-$(id -un)}
    [[ $DEFAULT_USER =~ ^[a-zA-Z_][a-zA-Z0-9_.-]*$ ]] || return 1
    DEFAULT_USER_DIRECTORY=$(getent passwd "$DEFAULT_USER" | cut -d: -f6) || return 1
    [[ $DEFAULT_USER_DIRECTORY =~ ^/[a-zA-Z0-9_./-]+$ && -d $DEFAULT_USER_DIRECTORY ]] || return 1
    [[ $DEFAULT_USER_DIRECTORY != / && $(stat -c %u "$DEFAULT_USER_DIRECTORY") == "$(id -u "$DEFAULT_USER")" ]] || return 1
    log info "MoonTrader owner: $DEFAULT_USER ($DEFAULT_USER_DIRECTORY)"
}

# Enhanced download link function with better error handling
function get_mt_link() {
    local cpu_arch=$1
    local archive_from=$2
    local link=""

    # Input validation
    if [[ -z "$cpu_arch" || -z "$archive_from" ]]; then
        log error "Missing required parameters for get_mt_link (cpu_arch: '$cpu_arch', archive_from: '$archive_from')"
        return 1
    fi

    if [[ $archive_from == "official" ]]; then
        case "$cpu_arch" in
        "AMD64")
            link="https://cdn3.moontrader.com/beta/linux-x86_64/MoonTrader-linux-x86_64.tar.xz"
            ;;
        "ARM")
            link="https://cdn3.moontrader.com/beta/linux-arm64/MoonTrader-linux-arm64.tar.xz"
            ;;
        *)
            log error "$(extract_tips "h_get_mt_official_link_error"): $cpu_arch"
            return 1
            ;;
        esac
    elif [[ $archive_from == "dropbox" ]]; then
        log select "$(extract_tips "h_select_installation_dropbox")"
        log example "https://www.dropbox.com/s/.../archive_name.tar.xz?dl=0"
        read -r -p "$(extract_tips "h_select_installation_dropbox_link"): " link || return 1
        while ! [[ $link == *".tar.xz"* ]]; do
            clear
            log warning "$(extract_tips "h_select_installation_dropbox_link_wrong")"
            log example "https://www.dropbox.com/s/.../...tar.xz?dl=0"
            read -r -p "$(extract_tips "h_select_installation_dropbox_link"): " link || return 1
        done
        link=${link/%\?dl=0/?dl=1}
    else
        log error "$(extract_tips "h_get_mt_link_error"): $archive_from"
        return 1
    fi


    [[ "$link" == https://* ]] || return 1
    # A full wget into a temporary directory, before package or system changes,
    # also works with CDNs which reject HEAD requests.
    printf '%s\n' "$link"
}

# Function to display the main menu
setup_install() {
    local selected_option=1

    while true; do
        clear
        log select "$(extract_tips "h_setup_install_text")"
        echo
        if [[ $selected_option -eq 1 ]]; then
            echo "1) [✔] $(extract_tips "h_setup_install_option_automatic")"
            echo "2) [ ] $(extract_tips "h_setup_install_option_custom")"
        else
            echo "1) [ ] $(extract_tips "h_setup_install_option_automatic")"
            echo "2) [✔] $(extract_tips "h_setup_install_option_custom")"
        fi
        echo
        log select "$(extract_tips "h_setup_install_tips")"
        read -r -n 1 input || exit 1
        case $input in
        1) selected_option=1 ;;
        2) selected_option=2 ;;
        "") break ;;
        [Qq]) echo && log info "$(extract_tips "h_exit")" && exit 0 ;;
        esac
    done

    INSTALL_OPTION=$((selected_option))
}

# Function to handle automatic installation setup
setup_automatic() {
    SETUP_CUSTOM_LINK=0
    SETUP_TIME=1
    SETUP_FAIL2BAN=1
    SETUP_MT_GUARDIAN=1
}

# Function to handle custom installation setup with multi-select options
setup_custom() {
    local custom_link_choice=0
    local time_choice=1
    local fail2ban_choice=1
    local guardian_choice=1

    while true; do
        clear
        log select "$(extract_tips "h_setup_custom_title")"
        echo
        if [[ $custom_link_choice -eq 0 ]]; then
            echo "1) [✔] MT Link: Official"
            echo "2) [ ] MT Link: Dropbox"
        else
            echo "1) [ ] MT Link: Official"
            echo "2) [✔] MT Link: Dropbox"
        fi
        if [[ $time_choice -eq 1 ]]; then
            echo "3) [✔] Setup Time(chrony)"
        else
            echo "3) [ ] Setup Time(chrony)"
        fi
        echo "4) [–] Firewall (managed separately)"
        if [[ $fail2ban_choice -eq 1 ]]; then
            echo "5) [✔] Setup Fail2Ban"
        else
            echo "5) [ ] Setup Fail2Ban"
        fi
        if [[ $guardian_choice -eq 1 ]]; then
            echo "6) [✔] Setup MT Guardian"
        else
            echo "6) [ ] Setup MT Guardian"
        fi
        echo
        log select "$(extract_tips "h_setup_install_tips")"
        read -r -n 1 input || exit 1
        case $input in
        1) custom_link_choice=$((1 - custom_link_choice)) ;;
        2) custom_link_choice=$((1 - custom_link_choice)) ;;
        3) time_choice=$((1 - time_choice)) ;;
        4) log info "SSH and firewall rules are managed separately" ;;
        5) fail2ban_choice=$((1 - fail2ban_choice)) ;;
        6) guardian_choice=$((1 - guardian_choice)) ;;
        "") break ;;
        [Qq]) echo && log info "$(extract_tips "h_exit")" && exit 0 ;;
        esac
    done

    SETUP_CUSTOM_LINK=$((custom_link_choice))
    SETUP_TIME=$((time_choice))
    SETUP_FAIL2BAN=$((fail2ban_choice))
    SETUP_MT_GUARDIAN=$((guardian_choice))
}

select_mode() {
    local input selected=1 i
    local names=("MTCore (default)" "Watchdog" "Telegram Bot Monitor" "Watchdog + Telegram Bot Monitor")
    local modes=(core watchdog monitor duo)
    while true; do
        clear
        log select "Operating mode"
        for i in "${!names[@]}"; do
            if (( selected == i+1 )); then
                echo "$((i+1))) [✔] ${names[i]}"
            else
                echo "$((i+1))) [ ] ${names[i]}"
            fi
        done
        log select "$(extract_tips "h_setup_install_tips")"
        read -r -n 1 input || exit 1
        case $input in
            [1-4]) selected=$input ;;
            "") MT_MODE=${modes[selected-1]}; break ;;
            [Qq]) exit 0 ;;
        esac
    done
}

guardian_options() {
    G_SERVER_NAME=$(hostname)
    TELEGRAM_BOT_TOKEN=
    TELEGRAM_CHAT_ID=
    (( SETUP_MT_GUARDIAN )) || return 0
    local name
    read -r -p "Guardian server name [$G_SERVER_NAME]: " name || return 1
    G_SERVER_NAME=${name:-$G_SERVER_NAME}
    read -r -s -p "Guardian notification token (Enter to skip): " TELEGRAM_BOT_TOKEN || return 1
    echo
    if [[ -n $TELEGRAM_BOT_TOKEN ]]; then
        [[ $TELEGRAM_BOT_TOKEN =~ ^[0-9]+:[a-zA-Z0-9_-]+$ ]] || return 1
        read -r -p "Telegram chat ID(s), space-separated: " TELEGRAM_CHAT_ID || return 1
        [[ $TELEGRAM_CHAT_ID =~ ^-?[0-9]+([[:blank:]]+-?[0-9]+)*$ ]] || return 1
    fi
}

ssh_port() {
    local port ports
    if [[ -n ${SSH_CONNECTION:-} ]]; then
        read -r _ _ _ port <<< "$SSH_CONNECTION"
    else
        ports=$(/usr/sbin/sshd -T | awk '$1=="port"{print $2}' | sort -u) || return 1
        port=$ports
    fi
    [[ $port =~ ^[1-9][0-9]{0,4}$ ]] && ((port <= 65535)) || return 1
    printf '%s\n' "$port"
}
# Enhanced swap enable function
function enable_swap() {
    local error_output exit_code

    log execution "$(extract_tips "h_setup_start") Swap"
    if ! free | awk '/^Swap:/ {exit !$2}'; then
        error_output=$(fallocate -l 2G /swapfile 2>&1)
        exit_code=$?
        if [ $exit_code -ne 0 ]; then
            log error "Failed to create swap file: $error_output"
            return $exit_code
        fi

        chmod 600 /swapfile || log error "Failed to set swap file permissions"

        error_output=$(mkswap /swapfile 2>&1)
        exit_code=$?
        if [ $exit_code -ne 0 ]; then
            log error "Failed to make swap: $error_output"
            return $exit_code
        fi

        error_output=$(swapon /swapfile 2>&1)
        exit_code=$?
        if [ $exit_code -ne 0 ]; then
            log error "Failed to enable swap: $error_output"
            return $exit_code
        fi

        bash -c 'echo "/swapfile none swap sw 0 0" >>/etc/fstab'
        log success "$(extract_tips "h_setup_complete") Swap"
    else
        log success "$(extract_tips "h_setup_already") Swap"
    fi
}

# Enhanced package installation function with better error handling
install_package() {
    local package_name=$1
    local error_output exit_code

    log execution "$(extract_tips "h_install_packages_start"): $package_name"

    if [[ $(dpkg-query -W -f='${Status}' "$package_name" 2>/dev/null) == "install ok installed" ]]; then
        log success "$(extract_tips "h_install_packages_already"): $package_name"
        return 0
    fi

    error_output=$(DEBIAN_FRONTEND=noninteractive apt install -y "$package_name" 2>&1)
    exit_code=$?

    if [ $exit_code -eq 0 ]; then
        log success "$(extract_tips "h_install_packages_complete"): $package_name"
    else
        log error "$(extract_tips "h_package_install_error"): $package_name (exit code: $exit_code)\nOutput: $error_output"
        return $exit_code
    fi

    return 0
}

# Separate configuration function for libtommath
configure_libtommath() {
    local lib_path
    local target_link

    if [ "$CPU_ARCH" == "AMD64" ]; then
        lib_path="/usr/lib/x86_64-linux-gnu"
    elif [ "$CPU_ARCH" == "ARM" ]; then
        lib_path="/usr/lib/aarch64-linux-gnu"
    else
        log error "Unknown CPU architecture: $CPU_ARCH"
        return 1
    fi

    target_link="$lib_path/libtommath.so.0"

    # Do not replace an existing ABI, even when it is a local symlink.
    [[ -e "$target_link" ]] && return 0
    [[ -f "$lib_path/libtommath.so.1" ]] || return 1
    ln -s libtommath.so.1 "$target_link"
}


# Only repair the exact malformed file emitted by the original installer.
# Other local rules (notably ignoreip) remain under the administrator's control.
check_jail() {
    local actions action p
    systemctl is-active --quiet fail2ban && systemctl is-enabled --quiet fail2ban || return 1
    fail2ban-client status sshd >/dev/null || return 1
    [[ $(fail2ban-client get sshd maxretry) == 3 &&
       $(fail2ban-client get sshd findtime) == 3600 &&
       $(fail2ban-client get sshd bantime) == 86400 ]] || return 1
    actions=$(fail2ban-client get sshd actions) || return 1
    while read -r action; do
        [[ $action =~ ^[[:alnum:]_.-]+$ ]] || continue
        p=$(fail2ban-client get sshd action "$action" port 2>/dev/null) || continue
        [[ $p == "$1" ]] && return 0
    done <<< "${actions//,/$'\n'}"
    return 1
}

configure_fail2ban() (
    local port=$1 old="$MT_FAIL2BAN/jail.local" drop="$MT_FAIL2BAN/jail.d/99-moontrader.local"
    local header="# Managed by MoonTrader_install" backup n changed=0 repair=0 live=0 enabled=0
    local broken=$'[sshd],\nport = ssh,\nfindtime = 3600,\nmaxretry = 3,\nbantime = 86400'
    [[ ! -L "$old" && ! -L "$drop" ]] || return 1
    if [[ -e "$drop" && $(head -n1 "$drop") != "$header" ]]; then
        echo "Unmanaged file: $drop" >&2
        return 1
    fi
    if [[ -f $old ]] && grep -Eq '^[[:space:]]*\[sshd\][[:space:]]*,' "$old"; then
        [[ $(cat "$old") == "$broken" ]] || { echo "Review $old manually" >&2; return 1; }
        repair=1
    fi
    systemctl is-active --quiet fail2ban && live=1
    systemctl is-enabled --quiet fail2ban && enabled=1
    backup=$(mktemp -d "$MT_FAIL2BAN/.moontrader.XXXXXXXX") || return 1
    [[ ! -f $drop ]] || cp -p "$drop" "$backup/drop" || return 1
    (( ! repair )) || cp -p "$old" "$backup/old" || return 1
    # shellcheck disable=SC2317  # Called by the EXIT trap
    rollback_jail() {
        (( changed )) || return 0
        if [[ -e $backup/drop ]]; then cp -p "$backup/drop" "$drop"; else rm -f "$drop"; fi
        (( ! repair )) || cp -p "$backup/old" "$old"
        if ((live)); then systemctl restart fail2ban; else systemctl stop fail2ban; fi
        ((enabled)) || systemctl disable fail2ban
        echo "Fail2Ban rollback attempted. Backup $backup" >&2
    }
    trap rollback_jail EXIT
    trap 'exit 1' INT TERM
    printf '%s\n' "$header" '[sshd]' 'enabled = true' 'backend = systemd' "port = $port" \
        'findtime = 3600' 'maxretry = 3' 'bantime = 86400' > "$backup/new" || return 1
    if [[ -f $drop ]]; then
        # The previous fork kept the operator allowlist in this drop-in.
        awk '/^[[:space:]]*ignoreip[[:space:]]*=/{print}' "$drop" >> "$backup/new" || return 1
    fi
    if (( !repair )) && cmp -s "$backup/new" "$drop" && check_jail "$port" 2>/dev/null; then
        rm -f "$backup/new" "$backup/drop"
        rmdir "$backup"
        log success "Fail2Ban sshd already active on $port/tcp"
        return 0
    fi
    changed=1
    if ((repair)); then
        sed 's/,$//' "$backup/old" > "$old" || return 1
    fi
    install -m 0644 "$backup/new" "$drop" || return 1
    fail2ban-client -t || return 1
    systemctl enable fail2ban && systemctl restart fail2ban || return 1
    for ((n=0; n<20; n++)); do
        if check_jail "$port" 2>/dev/null; then
            changed=0
            log success "Fail2Ban sshd active on $port/tcp. Backup $backup"
            return 0
        fi
        sleep 1
    done
    return 1
)
# Enhanced package update function
function update_packages() {
    local error_output exit_code

    log execution "$(extract_tips "h_update_packages_title")..."

    error_output=$(apt update 2>&1)
    exit_code=$?
    if [ $exit_code -ne 0 ]; then
        log error "$(extract_tips "h_update_packages_error"): Update failed (exit code: $exit_code)\nOutput: $error_output"
        return $exit_code
    fi

    log success "$(extract_tips "h_update_packages_complete")"
    return 0
}

# Only these two modules implement the controller and monitoring. The installation
# itself is Bash, including wget and GNU tar. Verify helpers before system changes.
fetch_guardian() {
    local file
    for file in guardian.py mt_health.py; do
        wget --no-config --max-redirect=0 --timeout=45 --tries=3 -q -O "$MT_WORK/$file" "$MT_SOURCE/$file" || return 1
    done
}

verify_guardian() (
    cd "$MT_WORK" || return 1
    sha256sum --check --strict --quiet <<'SHA256'
d52ad52b75df8e18a0277797c0277e3c250e38c86669687104bbafbae3459d54  guardian.py
f6c30f5352758ffa54040ba29ae3338a43c05d1291a8bb8281acb0aa05f1facd  mt_health.py
SHA256
)

# Work in a new private directory. No previous bot, settings or session is removed.
fresh_host() {
    local path d="$DEFAULT_USER_DIRECTORY/MTGuardian" uid
    uid=$(id -u "$DEFAULT_USER") || return 1
    # A previous CDN 403 can leave just the empty operator lock.
    if [[ -e "$d" || -L "$d" ]]; then
        [[ ! -L "$d" && -d "$d" && $(stat -c '%u:%a' "$d") == "$uid:700" ]] || return 1
        local other
        other=$(find "$d" -mindepth 1 -maxdepth 1 ! -name .guardian.lock -print -quit) || return 1
        [[ -z "$other" ]] || return 1
        path=$d/.guardian.lock
        if [[ -e "$path" || -L "$path" ]]; then
            [[ ! -L "$path" && -f "$path" && $(stat -c '%u:%a:%s:%h' "$path") == "$uid:600:0:1" ]] || return 1
            flock -n "$path" true || return 1
        fi
    fi
    for path in "$DEFAULT_USER_DIRECTORY"/{moontrader,MoonTrader,.config/moontrader-data} \
                "$MT_LIB" "$MT_ETC" "$MT_COMMAND" /usr/bin/MoonTrader \
                "$MT_SYSTEMD"/{mtguardian,moontrader-session,moontrader-session-watchdog,moontrader-session-monitor}.service; do
        if [[ -e "$path" || -L "$path" ]]; then
            echo "Existing installation or reserved path: $path" >&2
            return 1
        fi
    done
    if pgrep -x 'MTCore|BotClient' >/dev/null; then
        echo "Detected an active MoonTrader process" >&2
        return 1
    fi
}

fetch_archive() {
    local url=$1
    local -a redirect=()
    if [[ $url == https://cdn3.moontrader.com/* ]]; then redirect=(--max-redirect=0); fi
    log execution "Downloading MoonTrader.tar.xz with wget"
    (ulimit -f 524288 && wget --no-config "${redirect[@]}" --timeout=90 --tries=3 -q -O "$MT_WORK/MoonTrader.tar.xz" -- "$url") || return 1
    sha256sum "$MT_WORK/MoonTrader.tar.xz" || return 1
}

unpack_archive() {
    local archive=$1 dst=$2 expected f
    local -a required=()
    case "$MT_MODE" in
        core|watchdog) required=(MTCore) ;;
        monitor) required=(BotClient/BotClient) ;;
        duo) required=(MTCore BotClient/BotClient) ;;
        *) return 1 ;;
    esac
    case "$CPU_ARCH" in
        AMD64) expected="3e00" ;;
        ARM) expected="b700" ;;
        *) return 1 ;;
    esac
    # Reject links and special files before tar can create them. The generated
    # listing uses escaped names so a newline cannot hide a new record.
    LC_ALL=C tar --numeric-owner --quoting-style=escape -tvJf "$archive" |
        awk 'substr($0,1,1)!~/[d-]/ || $3 !~ /^[0-9]+$/ {bad=1}
             {total+=$3} END {exit (bad || !NR || NR>20000 || total>2147483648)}' || return 1
    mkdir -m 700 "$dst" || return 1
    tar -xJf "$archive" --keep-old-files --no-same-owner --no-same-permissions -C "$dst" || return 1
    for f in "${required[@]}"; do
        [[ -f $dst/$f && ! -L $dst/$f ]] || return 1
        [[ $(od -An -tx1 -N6 "$dst/$f" | tr -d ' \n') == 7f454c460201 &&
           $(od -An -tx1 -j18 -N2 "$dst/$f" | tr -d ' \n') == "$expected" ]] || return 1
        chmod 700 "$dst/$f" || return 1
    done
}

# One settings file for both halves of a pair. It is parsed as data, never sourced.
write_settings() {
    local args
    case "$MT_MODE" in
        core) args='--no-update ' ;;
        watchdog|duo) args='--watchdog-mode --no-update ' ;;
        monitor) args='' ;;
        *) return 1 ;;
    esac
    local server=${G_SERVER_NAME//\'/\'\\\'\'}
    printf "%s\n" "MT_ROLE=$MT_MODE" "MT_MANUAL_CORE=plain" \
        "MT_CORE_DIR=$DEFAULT_USER_DIRECTORY/moontrader" \
        "MT_DEFAULT_PROFILE_CONFIG=$DEFAULT_USER_DIRECTORY/.config/moontrader-data/data/default.profile" \
        "MT_CORE_ARGS='$args'" "BOT_CLIENT_ARGS=''" \
        "MT_CORE_SERVER_NAME='$server'" "TG_API_TOKEN=$TELEGRAM_BOT_TOKEN" "TG_CHAT_ID='$TELEGRAM_CHAT_ID'"
}

install_mt() {
    local owner=$DEFAULT_USER home=$DEFAULT_USER_DIRECTORY
    local group
    group=$(id -gn "$owner") || return 1
    # Write user files as their owner. Keep service code and launcher root-owned.
    if [[ ! -d $home/MTGuardian ]]; then
        runuser -u "$owner" -- mkdir -m 700 "$home/MTGuardian" || return 1
    fi
    # shellcheck disable=SC2016  # $1 belongs to the operator shell
    write_settings | runuser -u "$owner" -- /bin/bash -c \
        'umask 077; set -C; cat > "$1"' _ "$home/MTGuardian/MTGuardian.settings" || return 1
    printf '%s\n' '#!/bin/sh' 'exec /usr/local/bin/MoonTrader "$@"' > "$MT_WORK/new/start_mt.sh" || return 1
    chmod 700 "$MT_WORK/new/start_mt.sh" || return 1
    chown -R "$owner:$group" "$MT_WORK/new" || return 1
    mv -Tn "$MT_WORK/new" "$home/moontrader" || return 1
    [[ ! -e $MT_WORK/new ]]
}
# Enhanced time setup function
function setup_time() {
    local error_output exit_code

    log execution "$(extract_tips "h_install_packages_configure_start"): chrony"

    if ! timedatectl set-timezone Etc/UTC; then
        log warning "Failed to set timezone to UTC"
    fi

    # Enable and start the chronyd service
    error_output=$(systemctl enable chrony 2>&1)
    exit_code=$?
    if [ $exit_code -ne 0 ]; then
        log error "$(extract_tips "h_service_enable_error"): chrony (exit code: $exit_code)\nOutput: $error_output"
        return $exit_code
    fi

    # Configure the chrony service
    local chrony_config_lines=(
        '# Start of chrony configuration'
        'server 0.pool.ntp.org iburst'
        'server 1.pool.ntp.org iburst'
        'server 2.pool.ntp.org iburst'
        'server 3.pool.ntp.org iburst'
        'pool time.aws.com iburst'
        'minsources 2'
        'maxchange 1000 0 0'
        'makestep 0.1 1'
        'maxdrift 500'
        'maxslewrate 500'
        'driftfile /var/lib/chrony/drift'
        'rtcsync'
    )

    # Retain the package or administrator configuration for rollback.
    cp -p /etc/chrony/chrony.conf "/etc/chrony/chrony.conf.prev.$(date +%s)" || return 1
    if ! printf '%s\n' "${chrony_config_lines[@]}" >/etc/chrony/chrony.conf; then
        log error "Failed to write chrony configuration"
        return 1
    fi

    # Configure time sync for AWS EC2 if applicable
    if [[ $(dmidecode --string system-uuid 2>/dev/null) =~ ^[Ee][Cc]2 ]]; then
        sed -i '2i server 169.254.169.123 prefer iburst minpoll 4 maxpoll 4' /etc/chrony/chrony.conf
    fi

    error_output=$(systemctl restart chrony 2>&1)
    exit_code=$?
    if [ $exit_code -ne 0 ]; then
        log error "$(extract_tips "h_service_restart_error"): chronyd (exit code: $exit_code)\nOutput: $error_output"
        return $exit_code
    fi

    log success "$(extract_tips "h_install_packages_configure_complete"): chrony"
    return 0
}


# tmux lives in its own systemd unit. Updating Guardian must never signal a trading process.
session_unit() {
    local suffix=$1
    cat <<UNIT
# Managed by MoonTrader_install
[Unit]
Description=MoonTrader tmux server$suffix
After=local-fs.target

[Service]
Type=forking
User=$DEFAULT_USER
WorkingDirectory=~
UMask=0077
Restart=always
RestartSec=1
OOMPolicy=continue
ExecStart=/usr/bin/tmux -L moontrader$suffix -f /dev/null new-session -d -s base /usr/bin/sleep infinity

[Install]
WantedBy=multi-user.target
UNIT
}

guardian_unit() {
    cat <<UNIT
# Managed by MoonTrader_install
[Unit]
Description=MoonTrader Guardian
Wants=network-online.target $*
After=network-online.target $*

[Service]
User=$DEFAULT_USER
WorkingDirectory=~
UMask=0077
ExecStart=/usr/bin/python3 -I -u $MT_LIB/guardian.py --watch
Restart=on-failure
RestartSec=10
NoNewPrivileges=yes

[Install]
WantedBy=multi-user.target
UNIT
}

install_controller() {
    local name suffix enabled=false
    local -a suffixes=("") units=()
    if [[ $MT_MODE == duo ]]; then suffixes=(-watchdog -monitor); fi
    if ((SETUP_MT_GUARDIAN)); then enabled=true; fi
    install -d -m 755 "$MT_LIB" "$MT_ETC" || return 1
    install -m 644 "$MT_WORK/guardian.py" "$MT_WORK/mt_health.py" "$MT_LIB/" || return 1
    printf '{"user":"%s","role":"%s","guardian":%s}\n' "$DEFAULT_USER" "$MT_MODE" "$enabled" > "$MT_ETC/install.json" || return 1
    printf '%s\n' '#!/bin/sh' 'unset TMUX_TMPDIR' 'exec /usr/bin/python3 -I /usr/local/lib/moontrader/guardian.py "$@"' > "$MT_COMMAND" || return 1
    chmod 755 "$MT_COMMAND" || return 1
    for suffix in "${suffixes[@]}"; do
        name="moontrader-session$suffix.service"
        session_unit "$suffix" > "$MT_SYSTEMD/$name" || return 1
        units+=("$name")
    done
    guardian_unit "${units[@]}" > "$MT_SYSTEMD/mtguardian.service" || return 1
    systemctl daemon-reload || return 1
    systemctl enable --now "${units[@]}" || return 1
    if ((SETUP_MT_GUARDIAN)); then
        systemctl enable --now mtguardian.service || return 1
    fi
    for name in "${units[@]}"; do systemctl is-active --quiet "$name" || return 1; done
    if ((SETUP_MT_GUARDIAN)); then systemctl is-active --quiet mtguardian || return 1; fi
    "$MT_COMMAND" --status
}

# The previous fork uses the same service layout. Never touch its settings, sessions or archives.
update_guardian() {
    local f enabled=0
    [[ -f $MT_ETC/install.json && -f $MT_LIB/guardian.py && -f $MT_LIB/mt_health.py &&
       -x $MT_COMMAND && -f $MT_SYSTEMD/mtguardian.service ]] || return 1
    grep -Fqx "ExecStart=/usr/bin/python3 -I -u $MT_LIB/guardian.py --watch" "$MT_SYSTEMD/mtguardian.service" || return 1
    systemctl is-active --quiet mtguardian && enabled=1
    local backup
    backup=$(mktemp -d "$MT_LIB/backup.XXXXXXXX") || return 1
    cp -p "$MT_LIB/guardian.py" "$MT_LIB/mt_health.py" "$backup/" || return 1
    echo "Guardian backup $backup"
    for f in mt_health.py guardian.py; do
        install -m 644 "$MT_WORK/$f" "$backup/$f.new" || return 1
    done
    if mv "$backup/mt_health.py.new" "$MT_LIB/mt_health.py" &&
       mv "$backup/guardian.py.new" "$MT_LIB/guardian.py" &&
       "$MT_COMMAND" --status &&
       { (( ! enabled )) || { systemctl restart mtguardian && systemctl is-active --quiet mtguardian; }; }; then
        return 0
    fi
    cp -p "$backup/guardian.py" "$backup/mt_health.py" "$MT_LIB/" || return 1
    (( ! enabled )) || systemctl restart mtguardian
    return 1
}

setup_jail() {
    install_package python3-systemd && install_package fail2ban &&
        configure_fail2ban "$MT_SSH_PORT"
}

main() {
    set -o pipefail
    SCRIPT_LANG=en
    case "${1:-}" in
        --help) echo "install.sh [--update-guardian | --repair-fail2ban | --help]"; return ;;
        ""|--update-guardian|--repair-fail2ban) ;;
        *) echo "Unknown installer option" >&2; return 2 ;;
    esac
    check_root || exit 1
    check_os || exit 1
    check_arch || exit 1
    log info "$OS_NAME / $CPU_ARCH"
    [[ -d /run/systemd/system ]] || log error "systemd is required"
    exec 9>/run/moontrader-install.lock || exit 1
    flock -n 9 || log error "Installer is already running"
    MT_WORK=$(mktemp -d /tmp/moontrader-install.XXXXXXXX) || exit 1
    trap 'rm -rf -- "$MT_WORK"' EXIT
    trap 'exit 1' INT TERM
    if [[ ${1:-} == --repair-fail2ban ]]; then
        MT_SSH_PORT=$(ssh_port) || log error "Cannot identify a single SSH port"
        update_packages || log error "Package index update failed"
        setup_jail || log error "Fail2Ban repair failed"
        return 0
    fi
    if [[ ${1:-} == --update-guardian ]]; then
        fetch_guardian || log error "Guardian download failed"
        verify_guardian || log error "Guardian checksum mismatch"
        update_guardian || log error "Guardian update failed"
        echo "Guardian updated"
        return 0
    fi

    select_language
    get_user || log error "Cannot determine installation owner"
    fresh_host || log error "Fresh install only. Existing files left in place."
    setup_install
    if [[ $INSTALL_OPTION -eq 1 ]]; then
        setup_automatic
    else
        setup_custom
    fi
    select_mode
    if ((SETUP_FAIL2BAN)); then
        MT_SSH_PORT=$(ssh_port) || log error "Cannot identify a single SSH port. Check SSH_CONNECTION."
        log info "Fail2Ban sshd: $MT_SSH_PORT/tcp"
    fi
    guardian_options || log error "Invalid Guardian configuration"

    local source=official package
    if ((SETUP_CUSTOM_LINK)); then source=dropbox; fi
    SETUP_MT_LINK=$(get_mt_link "$CPU_ARCH" "$source") || log error "Invalid archive URL"
    fetch_guardian || log error "Guardian download failed"
    verify_guardian || log error "Cannot verify Guardian. Download the latest install.sh."
    fetch_archive "$SETUP_MT_LINK" || log error "Archive download failed"
    if ! command -v xz >/dev/null; then
        update_packages || log error "Package index update failed"
        install_package xz-utils || log error "xz-utils required"
    fi
    unpack_archive "$MT_WORK/MoonTrader.tar.xz" "$MT_WORK/new" || log error "Archive or selected executable is invalid"
    rm -f "$MT_WORK/MoonTrader.tar.xz"

    log title "$(extract_tips "h_install_title")"
    log info "SSH and firewall rules are managed separately. Check UDP 4242 if needed."
    update_packages || log error "Package index update failed"
    local required_packages=(
        apt-transport-https dmidecode htop mc screen tmux psmisc
        libncurses6 libtommath1 p7zip-full git ca-certificates python3
    )
    for package in "${required_packages[@]}"; do
        install_package "$package" || log error "Failed to install $package"
    done
    configure_libtommath || log error "Check libtommath.so.0"
    /usr/bin/python3 -I -c 'import sys; sys.exit(sys.version_info < (3, 8))' ||
        log error "Guardian requires Python 3.8+"
    if [[ ! -e /swapfile && ! -L /swapfile ]]; then
        enable_swap || log warning "Swap setup failed, continuing..."
    fi
    if ((SETUP_TIME)) && ! systemctl is-active --quiet chrony; then
        install_package chrony || log error "Cannot install chrony"
        setup_time || log error "chrony setup failed"
    fi
    if ((SETUP_FAIL2BAN)); then
        setup_jail || log error "Fail2Ban configuration or live sshd check failed"
    fi
    fresh_host || log error "Installation state changed. No application files replaced."
    install_mt || log error "Cannot install MoonTrader"
    install_controller || log error "Inspect systemctl status moontrader-session* mtguardian"
    log title "$(extract_tips "h_complete_install_title")"
    log info "$DEFAULT_USER / $DEFAULT_USER_DIRECTORY/moontrader / $MT_MODE"
    if [[ $MT_MODE == duo ]]; then
        log hint "MoonTrader watchdog  |  Ctrl+B, D  |  MoonTrader monitor"
        log hint "MoonTrader watchdog --stop  |  MoonTrader monitor --stop"
    else
        log hint "MoonTrader  |  Ctrl+B, D  |  MoonTrader --attach  |  MoonTrader --stop"
    fi
    log hint "MoonTrader --status"
    if [[ -e /run/reboot-required ]]; then log warning "Reboot requested by OS. Schedule it manually."; fi
}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then
    main "$@"
fi
}
