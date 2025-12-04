import voluptuous as vol
from homeassistant.components.media_player import (
    PLATFORM_SCHEMA,
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
)
from homeassistant.const import CONF_NAME, CONF_UNIQUE_ID, STATE_OFF, STATE_ON, STATE_UNKNOWN
from homeassistant.helpers.entity_platform import async_get_current_platform
from homeassistant.helpers import config_validation as cv
from homeassistant.core import callback
import homeassistant.components.mqtt as mqtt
import json
import logging

_LOGGER = logging.getLogger(__name__)

DOMAIN = 'denon_ir'
SERVICE_SEND_IR_COMMAND = 'send_ir_command'

# Определение схемы конфигурации
PLATFORM_SCHEMA = PLATFORM_SCHEMA.extend({
    vol.Optional(CONF_NAME, default='Denon AVR-1611'): cv.string,
    vol.Required('tasmota_device_topic'): cv.string,
    vol.Optional('device_class', default='speaker'): cv.string,  # Добавляем параметр device_class
    vol.Optional(CONF_UNIQUE_ID): cv.string,
    vol.Required('ir_commands'): vol.Schema({
        vol.Required('power_on'): cv.string,
        vol.Required('power_off'): cv.string,
        vol.Optional('mute', default='{"Protocol":"DENON","Bits":48,"Data":"0x2A4C0288E864"}'): cv.string,
        vol.Optional('volume_up', default='{"Protocol":"DENON","Bits":48,"Data":"0x2A4C0288E865"}'): cv.string,
        vol.Optional('volume_down', default='{"Protocol":"DENON","Bits":48,"Data":"0x2A4C0288E866"}'): cv.string,
        vol.Required('sources'): vol.Schema({
            cv.string: cv.string,
        }),
    }),
})

# Поддерживаемые функции
SUPPORT_DENON_IR = (
    MediaPlayerEntityFeature.TURN_ON |
    MediaPlayerEntityFeature.TURN_OFF |
    MediaPlayerEntityFeature.VOLUME_STEP |
    MediaPlayerEntityFeature.SELECT_SOURCE
)

async def async_setup_platform(hass, config, async_add_entities, discovery_info=None):
    _LOGGER.debug("Setting up Denon IR Media Player")
    # Извлечение параметров конфигурации
    device_name = config.get(CONF_NAME)
    tasmota_device_topic = config.get('tasmota_device_topic')
    device_class = config.get('device_class')
    unique_id = config.get('unique_id')
    ir_commands = config.get('ir_commands')
    sources = ir_commands.get('sources')

    platform = async_get_current_platform()
    
    # Регистрация службы сущности с использованием правильной схемы
    platform.async_register_entity_service(
        SERVICE_SEND_IR_COMMAND,
        {
            vol.Required('command'): cv.string,
        },
        'async_send_ir_command'
    )

    entity = DenonIRMediaPlayer(device_name, hass, tasmota_device_topic, device_class, unique_id, ir_commands, sources)
    
    # Подписка на MQTT топик для получения данных о принятых ИК-командах
    # await mqtt.async_subscribe(hass, f'tele/{tasmota_device_topic}/RESULT', entity.handle_mqtt_message, 1)

    async_add_entities([entity])

class DenonIRMediaPlayer(MediaPlayerEntity):
    def __init__(self, device_name, hass, tasmota_device_topic, device_class, unique_id, ir_commands, sources):
        _LOGGER.debug("Initializing Denon IR Media Player")
        self._attr_name = device_name
        self._state = STATE_UNKNOWN  # Используем STATE_UNKNOWN
        self._hass = hass
        self._tasmota_device_topic = tasmota_device_topic
        self._attr_device_class = device_class
        self._ir_commands = ir_commands
        self._attr_unique_id = unique_id
        self._source = None
        self._sources = sources
        self._reverse_sources = {json.loads(v)['Data']: k for k, v in sources.items()}  # Для обратного поиска по коду
        self._reverse_commands = {json.loads(v)['Data']: k for k, v in ir_commands.items() if k not in ['sources']}  # Для обратного поиска по командам

    @property
    def device_info(self):
        return {
            "identifiers": {(DOMAIN, self._attr_unique_id)} if self._attr_unique_id else {(DOMAIN, self._attr_name)},
            "name": self._attr_name,
            "model": "AVR-1611 (IR via Tasmota)",
            "manufacturer": "Denon",
        }

    @property
    def state(self):
        return self._state

    @property
    def supported_features(self):
        return SUPPORT_DENON_IR

    @property
    def source(self):
        return self._source

    @property
    def source_list(self):
        return list(self._sources.keys())

    async def async_turn_on(self):
        await self.send_ir_payload(self._ir_commands['power_on'])
        self.set_state(STATE_ON)

    async def async_turn_off(self):
        await self.send_ir_payload(self._ir_commands['power_off'])
        self.set_state(STATE_OFF)

    async def async_volume_up(self):
        await self.send_ir_payload(self._ir_commands['volume_up'])

    async def async_volume_down(self):
        await self.send_ir_payload(self._ir_commands['volume_down'])

    async def async_mute_volume(self, mute):
        await self.send_ir_payload(self._ir_commands['mute'])

    async def async_select_source(self, source):
        if source in self._sources:
            command = self._sources[source]
            await self.send_ir_payload(command)
            self._source = source

    @callback
    async def send_ir_payload(self, payload):
        # Отправка MQTT сообщения на устройство Tasmota
        await mqtt.async_publish(
            self.hass,
            f'cmnd/{self._tasmota_device_topic}/IRsend',
            payload
        )

    async def async_send_ir_command(self, **kwargs):
        command = kwargs.get('command')
        if command in self._ir_commands:
            if command in ['power_on', 'power_off', 'mute', 'volume_up', 'volume_down']:
                await self.send_ir_payload(self._ir_commands[command])
                if command == 'power_on':
                    self.set_state(STATE_ON)
                elif command == 'power_off':
                    self.set_state(STATE_OFF)
            elif command in self._sources:
                await self.send_ir_payload(self._sources[command])
                self._source = command

    def set_state(self, state):
        self._state = state
        self.async_write_ha_state()

    async def handle_mqtt_message(self, msg):
        _LOGGER.debug("Received MQTT message: %s", msg.payload)
        data = msg.payload
        try:
            payload = json.loads(data)
            received_code = payload.get('IrReceived', {}).get('Data')
            if received_code:
                _LOGGER.debug("Received IR code: %s", received_code)
                # Поиск по коду для приема
                if received_code == json.loads(self._ir_commands['power_on'])['Data']:
                    self.set_state(STATE_ON)
                elif received_code == json.loads(self._ir_commands['power_off'])['Data']:
                    self.set_state(STATE_OFF)
                else:
                    # Поиск по источникам
                    if received_code in self._reverse_sources:
                        source_name = self._reverse_sources[received_code]
                        self._source = source_name
                        #await self.async_update_ha_state()
                        self.async_write_ha_state()
                    elif received_code in self._reverse_commands:
                        command = self._reverse_commands[received_code]
                        if command == 'power_on':
                            self.set_state(STATE_ON)
                        elif command == 'power_off':
                            self.set_state(STATE_OFF)
        except ValueError:
            _LOGGER.error("Failed to parse JSON from MQTT message: %s", data)
            pass  # Если данные не могут быть разобраны как JSON, просто игнорируем их

    async def async_added_to_hass(self):
        """Подписываемся на MQTT-топики при добавлении сущности."""
        await super().async_added_to_hass()
        await mqtt.async_subscribe(self.hass, f'tele/{self._tasmota_device_topic}/RESULT', self.handle_mqtt_message, 1)
