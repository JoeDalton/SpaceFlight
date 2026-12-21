"""
Campaign mode: the state shared between a playthrough's missions, its rules
(commit, failure, rewind, replay), its save files and the per-mission session
missions write to; and the shipped campaigns (:data:`CAMPAIGNS`, the demo
one in :mod:`~space_flight.campaign.demo`) with their developer presets.

Pure Python, no Panda3D import: everything here is unit-tested directly.
"""

from space_flight.campaign.demo import DEMO
from space_flight.campaign.rules import Campaign

#: The shipped campaigns, by id (the id a save's CampaignState.campaign_id holds)
CAMPAIGNS: dict[str, Campaign] = {DEMO.id: DEMO}
