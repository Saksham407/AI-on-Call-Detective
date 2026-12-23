from connectors.config import ConfigConnector
from connectors.git_diff import GitDiffConnector
from connectors.git_history import GitHistoryConnector
from connectors.lineage import LineageConnector
from connectors.logs import LogsConnector
from connectors.metrics import MetricsConnector
from connectors.past_incidents import PastIncidentsConnector
from connectors.permissions import PermissionsConnector
from connectors.run_history import RunHistoryConnector
from connectors.schema import SchemaConnector
from connectors.service_health import ServiceHealthConnector
from connectors.sql_select import SqlSelectConnector

CONNECTOR_CLASSES = {
    "logs": LogsConnector,
    "run_history": RunHistoryConnector,
    "metrics": MetricsConnector,
    "sql_select": SqlSelectConnector,
    "schema": SchemaConnector,
    "git_history": GitHistoryConnector,
    "git_diff": GitDiffConnector,
    "config": ConfigConnector,
    "lineage": LineageConnector,
    "service_health": ServiceHealthConnector,
    "past_incidents": PastIncidentsConnector,
    "permissions": PermissionsConnector,
}

REGISTRY = CONNECTOR_CLASSES
CONNECTORS = CONNECTOR_CLASSES


def get_connector(name, **kwargs):
    try:
        connector_class = CONNECTOR_CLASSES[name]
    except KeyError as exc:
        raise KeyError(f"unknown connector: {name}") from exc
    return connector_class(**kwargs)


def create_connector(name, **kwargs):
    return get_connector(name, **kwargs)


def connector_names():
    return list(CONNECTOR_CLASSES.keys())


get = get_connector


def list_connectors():
    return [
        {
            "name": connector_class.name,
            "description": connector_class.description,
            "argument_schema": connector_class.argument_schema,
        }
        for connector_class in CONNECTOR_CLASSES.values()
    ]


def all_connectors(**kwargs):
    return {
        name: connector_class(**kwargs)
        for name, connector_class in CONNECTOR_CLASSES.items()
    }


def build_registry(**kwargs):
    return all_connectors(**kwargs)
