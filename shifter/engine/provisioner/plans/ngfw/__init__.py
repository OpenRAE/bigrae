"""Setup plans for NGFW device lifecycle and policy operations."""

from plans.ngfw.configure_subnets import NGFWConfigureSubnetsPlan, NGFWRemoveSubnetsPlan
from plans.ngfw.provision import NGFWProvisionPlan
from plans.ngfw.start import NGFWStartPlan
from plans.ngfw.stop import NGFWStopPlan

__all__ = ["NGFWConfigureSubnetsPlan", "NGFWProvisionPlan", "NGFWRemoveSubnetsPlan", "NGFWStartPlan", "NGFWStopPlan"]
