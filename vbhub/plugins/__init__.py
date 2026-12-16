"""Plugin registry. To add one: write a Plugin subclass and register it here."""
from .base import Plugin, run_watch, to_grid, to_message
from .air import AirPlugin
from .art import ArtPlugin
from .aurora import AuroraPlugin
from .birthdays import BirthdaysPlugin, NextMonthBirthdaysPlugin
from .business import BusinessPlugin
from .calendar import CalendarPlugin, CountdownPlugin
from .dadjoke import DadJokePlugin
from .facts import FactsPlugin
from .feeds import GoodNewsPlugin, SciencePlugin
from .flights import FlightsPlugin
from .forecast import ForecastPlugin
from .gas import GasPlugin
from .health import HealthPlugin
from .homeassistant import HomeAssistantPlugin
from .lake import LakePlugin
from .metronorth import MetroNorthPlugin
from .mlb import MLBPlugin
from .morning import MorningPlugin
from .movies import MoviesPlugin
from .news import NewsPlugin
from .nfl import NFLPlugin
from .nws import NWSPlugin
from .occasions import OccasionsPlugin
from .onthisday import OnThisDayPlugin
from .planes import PlanesPlugin
from .playoffs import PlayoffsPlugin
from .quakes import QuakesPlugin
from .quote import QuotePlugin
from .releases import ReleasesPlugin
from .ruuvi import RuuviPlugin
from .sky import SkyPlugin
from .skywatch import SkywatchPlugin
from .smoker import SmokerPlugin
from .snowfall import SnowfallPlugin
from .stocks import StocksPlugin
from .teams import TeamsPlugin
from .tours import ToursPlugin
from .trip import TripPlugin
from .trivia import TriviaPlugin
from .weather import WeatherPlugin
from .word import WordPlugin

REGISTRY: dict[str, type[Plugin]] = {
    p.name: p for p in (WeatherPlugin, CalendarPlugin, CountdownPlugin, FactsPlugin, HealthPlugin,
                        NFLPlugin, MLBPlugin, StocksPlugin, SmokerPlugin, TripPlugin, MorningPlugin, OccasionsPlugin,
                        QuotePlugin, OnThisDayPlugin, NWSPlugin, AuroraPlugin, WordPlugin, TriviaPlugin,
                        SkyPlugin, ArtPlugin, BirthdaysPlugin, NextMonthBirthdaysPlugin, ForecastPlugin,
                        NewsPlugin, SkywatchPlugin, MetroNorthPlugin, TeamsPlugin, PlayoffsPlugin, AirPlugin,
                        LakePlugin, SnowfallPlugin, QuakesPlugin, GasPlugin, ReleasesPlugin, ToursPlugin,
                        MoviesPlugin, DadJokePlugin, PlanesPlugin, HomeAssistantPlugin, GoodNewsPlugin,
                        SciencePlugin, FlightsPlugin, BusinessPlugin, RuuviPlugin)
}

__all__ = ["Plugin", "REGISTRY", "run_watch", "to_grid", "to_message"]
