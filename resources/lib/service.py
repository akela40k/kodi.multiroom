import sys
import os

# Добавляем путь до встроенных библиотек
addon_dir = os.path.dirname(__file__)
vendor_path = os.path.join(addon_dir, '..', '..', 'vendor')
sys.path.insert(0, vendor_path)



import sys
import os
import xbmc
import xbmcgui
import xbmcaddon
import json
import time
from zeroconf import Zeroconf, ServiceBrowser, ServiceListener

addon = xbmcaddon.Addon()
__scriptname__ = addon.getAddonInfo('name')

# Жёстко заданные параметры
# REMOTE_KODI_IP = "192.168.1.8"
# REMOTE_KODI_PORT = 8080
# CHECK_INTERVAL = 10  # Проверка каждые 10 секунд
# Берем из settings.xml
REMOTE_KODI_IP = addon.getSetting("remote_ip")
REMOTE_KODI_PORT = int(addon.getSetting("remote_port"))
CHECK_INTERVAL = int(addon.getSetting("check_interval"))


class KodiServiceListener(ServiceListener):
    def __init__(self, parent):
        self.parent = parent
        self.services = []

    def add_service(self, zc, type_, name):
        info = zc.get_service_info(type_, name)
        if info and info.port != 9090:  # Игнорируем EventServer
            self.services.append({
                'name': name.replace('._xbmc-jsonrpc-h._tcp.local.', ''),
                'ip': info.parsed_addresses()[0],
                'port': info.port,
                'type': type_
            })
            xbmc.log(f"Found Kodi: {info.parsed_addresses()[0]}:{info.port}", xbmc.LOGINFO)
    def remove_service(self, zc, type_, name):
        pass  # Не требуется для нашего случая

    def update_service(self, zc, type_, name):
        pass  # Не требуется для нашего случая



class KodiRemotePlayer(xbmc.Player):
    def __init__(self):
        super(KodiRemotePlayer, self).__init__()
        self.running = True
        self.load_settings()
        self.running = True
        self.discovered_kodis = []

    def load_settings(self):
        """Загрузка настроек из settings.xml"""
        self.use_zeroconf = addon.getSettingBool('zeroconf_search')
        self.remote_ip = addon.getSetting('remote_ip')
        self.remote_port = int(addon.getSetting('remote_port'))
        self.check_interval = int(addon.getSetting('check_interval'))
        self.show_notifications = addon.getSettingBool('show_notifications')

    def discover_kodis(self):
        """Поиск Kodi через Zeroconf"""
        if not self.use_zeroconf:
            return []

        zeroconf = Zeroconf()
        listener = KodiServiceListener(self)
        browser = ServiceBrowser(zeroconf, "_xbmc-jsonrpc-h._tcp.local.", listener)

        # Даем время для обнаружения (3 секунды)
        end_time = time.time() + 3
        while time.time() < end_time:
            xbmc.sleep(100)

        zeroconf.close()
        return listener.services

    def json_rpc_request(self, ip, port, method, params=None):
        """Универсальный JSON-RPC запрос"""
        try:
            import urllib.request
            url = f"http://{ip}:{port}/jsonrpc"
            data = json.dumps({
                "jsonrpc": "2.0",
                "method": method,
                "id": 1,
                "params": params or {}
            }).encode('utf-8')

            req = urllib.request.Request(
                url,
                data=data,
                headers={'Content-Type': 'application/json'}
            )
            with urllib.request.urlopen(req, timeout=2) as response:
                return json.loads(response.read().decode('utf-8'))
        except Exception as e:
            xbmc.log(f"RPC Error ({ip}:{port}): {str(e)}", xbmc.LOGERROR)
            return None

    def get_playback_info(self, ip=None, port=None):
        """Получение информации о воспроизведении"""
        target_ip = ip or self.remote_ip
        target_port = port or self.remote_port

        if not target_ip or not target_port:
            return None

        try:
            # 1. Проверяем активные плееры
            players = self.json_rpc_request(target_ip, target_port, "Player.GetActivePlayers")
            if not players or not players.get('result'):
                return None

            player_id = players['result'][0]['playerid']

            # 2. Получаем статус воспроизведения
            status = self.json_rpc_request(target_ip, target_port, "Player.GetProperties", {
                "playerid": player_id,
                "properties": ["speed", "time", "totaltime"]
            })
            if not status or status.get('result', {}).get('speed', 0) == 0:
                return None

            # 3. Получаем информацию о файле
            item = self.json_rpc_request(target_ip, target_port, "Player.GetItem", {
                "playerid": player_id,
                "properties": ["title", "file", "showtitle", "season", "episode"]
            })
            if not item:
                return None

            return {
                **status.get('result', {}),
                'item': item.get('result', {}).get('item', {}),
                'playerid': player_id,
                'ip': target_ip,
                'port': target_port
            }
        except Exception as e:
            xbmc.log(f"Playback info error ({target_ip}:{target_port}): {str(e)}", xbmc.LOGERROR)
            return None

        
    def show_continue_dialog(self, playback):
        """Диалог продолжения воспроизведения"""
        item = playback.get('item', {})
        title = item.get('title', item.get('file', 'Неизвестный файл'))

        if item.get('showtitle'):
            title = f"{item['showtitle']} S{item['season']:02d}E{item['episode']:02d}"

        time_info = playback.get('time', {})
        pos_str = f"{time_info.get('hours', 0):02d}:{time_info.get('minutes', 0):02d}:{time_info.get('seconds', 0):02d}"

        dialog = xbmcgui.Dialog()
        ret = dialog.yesno(
            heading="Обнаружено воспроизведение",
            message=f"На устройстве {REMOTE_KODI_IP} сейчас играет:\n{title}\nПозиция: {pos_str}\n\nПродолжить здесь?",
            nolabel="Нет",
            yeslabel="Да"
        )

        if ret:
            self.transfer_playback(playback)

    # def wait_for_player(self, timeout=10.0, interval=0.5):
    #     """Ждём, пока плеер начнёт играть"""
    #     end_time = time.time() + timeout
    #     while time.time() < end_time:
    #         if xbmc.Player().isPlaying():
    #             return True
    #         time.sleep(interval)
    #     return False

    def wait_for_player(self, timeout=60.0, interval=0.5):
        """Ожидает, пока плеер начнет воспроизведение, в течение timeout секунд"""
        elapsed = 0
        while elapsed < timeout:
            if xbmc.Player().isPlaying():
                return True
            xbmc.sleep(int(interval * 1000))  # sleep принимает миллисекунды
            elapsed += interval
        xbmc.log("Плеер не запустился за отведённое время", level=xbmc.LOGWARNING)
        return False

    def transfer_playback(self, playback):
        """Перенос воспроизведения на текущее устройство"""
        item = playback['item']
        time_info = playback.get('time', {})
        seconds = (time_info.get('hours', 0) * 3600 +
                   time_info.get('minutes', 0) * 60 +
                   time_info.get('seconds', 0))

        play_item = xbmcgui.ListItem(item.get('title', ''), path=item['file'])

        if item.get('showtitle'):
            play_item.setInfo('video', {
                'tvshowtitle': item['showtitle'],
                'season': item['season'],
                'episode': item['episode']
            })

        self.play(item['file'], play_item)
        timeout = 60
        interval = 0.5
        elapsed = 0
        while elapsed < timeout:
            if self.isPlayingVideo():
                xbmc.log("🎬 Видео запущено", level=xbmc.LOGINFO)
                break
            xbmc.sleep(int(interval * 1000))
            elapsed += interval
        else:
            xbmc.log("❌ Видео не запустилось за 60 секунд", level=xbmc.LOGWARNING)
            return

        # Ждём, пока начнётся воспроизведение (время > 0)
        while self.getTime() == 0.0:
            xbmc.sleep(200)

        # Делаем перемотку
        xbmc.log("⏩ Перематываем к 120 секунде", level=xbmc.LOGINFO)

        self.seekTime(seconds)

    # def run(self):
    #     """Основной цикл проверки"""
    #     monitor = xbmc.Monitor()
    #
    #     while not monitor.abortRequested():
    #         if not self.isPlaying():  # Если на этом Kodi ничего не играет
    #             playback = self.get_playback_info()
    #             if playback:
    #                 self.show_continue_dialog(playback)
    #
    #         # Ожидаем CHECK_INTERVAL секунд или завершения
    #         if monitor.waitForAbort(CHECK_INTERVAL):
    #             break
    def run(self):
        """Основной цикл работы плагина"""
        monitor = xbmc.Monitor()

        while not monitor.abortRequested():
            try:
                if not self.isPlaying():
                    # В зависимости от режима работы
                    if self.use_zeroconf:
                        for kodi in self.discover_kodis():
                            playback = self.get_playback_info(kodi['ip'], kodi['port'])
                            if playback:
                                self.show_continue_dialog(playback)
                                break
                    else:
                        playback = self.get_playback_info(self.remote_ip, self.remote_port)
                        if playback:
                            self.show_continue_dialog(playback)
            except Exception as e:
                xbmc.log(f"Main loop error: {str(e)}", xbmc.LOGERROR)

            if monitor.waitForAbort(self.check_interval):
                break

    def run_test(self):
        """Тест: воспроизведение файла и перемотка к 2 минутам"""
        test_file = "smb://QNAP/Public/Video/tvshow/Rick and Morty/Season 1/Rick.and.Morty.s01e05.avi"
        play_item = xbmcgui.ListItem("Rick and Morty S01E05", path=test_file)
        self.play(test_file, play_item)
        timeout = 60
        interval = 0.5
        elapsed = 0
        while elapsed < timeout:
            if self.isPlayingVideo():
                xbmc.log("🎬 Видео запущено", level=xbmc.LOGINFO)
                break
            xbmc.sleep(int(interval * 1000))
            elapsed += interval
        else:
            xbmc.log("❌ Видео не запустилось за 60 секунд", level=xbmc.LOGWARNING)
            return

        # Ждём, пока начнётся воспроизведение (время > 0)
        while self.getTime() == 0.0:
            xbmc.sleep(200)

        # Делаем перемотку
        xbmc.log("⏩ Перематываем к 120 секунде", level=xbmc.LOGINFO)
        self.seekTime(120)




if __name__ == '__main__':
    player = KodiRemotePlayer()
    player.run()