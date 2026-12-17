"""Provisioner database access: connection, range state, operation input, and result appends."""

from db.appends import OperationRef, append_operation_step_result
from db.connection import get_db_connection
from db.core import (
    get_range_data_by_request_id,
    mark_range_instances_destroyed,
    update_range_status,
    write_provisioned_state,
)
from db.ngfw import get_ngfw_data_by_request_id, get_user_ngfw_data
from db.operation_input import (
    OperationInputError,
    RaesOperationRun,
    get_activation_operation_input,
    get_operation_input,
    get_raes_operation_input,
)

__all__ = [
    "OperationInputError",
    "OperationRef",
    "RaesOperationRun",
    "append_operation_step_result",
    "get_activation_operation_input",
    "get_db_connection",
    "get_ngfw_data_by_request_id",
    "get_operation_input",
    "get_raes_operation_input",
    "get_range_data_by_request_id",
    "get_user_ngfw_data",
    "mark_range_instances_destroyed",
    "update_range_status",
    "write_provisioned_state",
]
