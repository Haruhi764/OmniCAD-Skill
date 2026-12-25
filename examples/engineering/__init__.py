"""Deterministic source jobs for the original engineering corpus."""
from .architecture import offices, elevations, staircase
from .civil import abutment, trestle, culvert
from .landscape import waterfront
from .mechanical import rocker, tubesheet, clamp_rail
from .structures import column_base, workshop

SCENES = (offices, elevations, staircase, abutment, trestle, column_base, workshop,
          rocker, tubesheet, clamp_rail, waterfront, culvert)
