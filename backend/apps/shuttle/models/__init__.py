"""Models of the shuttle app, split by aggregate.

The re-exports keep ``from shuttle.models import TsKv`` working,
and Django discovers the models through this package.
"""

from shuttle.models.attribute import AttributeKv
from shuttle.models.controller import Controller, ControllerFile
from shuttle.models.relation import Relation
from shuttle.models.rpc import RPCMessage
from shuttle.models.ts_kv import TsKv, TsKvDictionary, TsKvLatest

__all__ = [
    "AttributeKv",
    "Controller",
    "ControllerFile",
    "Relation",
    "RPCMessage",
    "TsKv",
    "TsKvDictionary",
    "TsKvLatest",
]
