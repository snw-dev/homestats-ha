DOMAIN = "homestats"

# Push target type (see client.TARGETS); entries made before 1.4 have none
# and mean the HomeStats collector.
CONF_TARGET = "target"
CONF_TOKEN = "token"  # optional; blank means no Authorization header

CONF_NAME_FILTER = "name_filter"
CONF_SCAN_INTERVAL = "scan_interval"
DEFAULT_SCAN_INTERVAL = 30

# Push (Home Assistant -> collector via POST /api/v1/agent/report).
# Uses the same API token as pulling; that token needs the agent scope:
# `homestats token create -name NAME -scope read,agent`.
CONF_CPU_ENTITY = "cpu_entity"
CONF_MEM_ENTITY = "mem_entity"
CONF_TEMPERATURE_ENTITIES = "temperature_entities"
CONF_DISK_ENTITIES = "disk_entities"
CONF_EXTRA_ENTITIES = "extra_entities"
