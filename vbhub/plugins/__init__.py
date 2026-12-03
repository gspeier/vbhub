"""Plugin registry. To add one: write a Plugin subclass and register it here."""
from .base import Plugin, run_watch, to_grid, to_message
from .art import ArtPlugin
from .aurora import AuroraPlugin
from .birthdays import BirthdaysPlugin, NextMonthBirthdaysPlugin
from .calendar import CalendarPlugin, CountdownPlugin
from .facts import FactsPlugin
from .forecast import ForecastPlugin
from .health import HealthPlugin
from .metronorth import MetroNorthPlugin
from .mlb import MLBPlugin
from .morning import MorningPlugin
from .news import NewsPlugin
from .nfl import NFLPlugin
from .nws import NWSPlugin
from .occasions import OccasionsPlugin
from .onthisday import OnThisDayPlugin
from .quote import QuotePlugin
from .sky import SkyPlugin
from .skywatch import SkywatchPlugin
from .smoker import SmokerPlugin
from .stocks import StocksPlugin
from .trip import TripPlugin
from .trivia import TriviaPlugin
from .weather import WeatherPlugin
from .word import WordPlugin

REGISTRY: dict[str, type[Plugin]] = {
    p.name: p for p in (WeatherPlugin, CalendarPlugin, CountdownPlugin, FactsPlugin, HealthPlugin,
                        NFLPlugin, MLBPlugin, StocksPlugin, SmokerPlugin, TripPlugin, MorningPlugin, OccasionsPlugin,
                        QuotePlugin, OnThisDayPlugin, NWSPlugin, AuroraPlugin, WordPlugin, TriviaPlugin,
                        SkyPlugin, ArtPlugin, BirthdaysPlugin, NextMonthBirthdaysPlugin, ForecastPlugin,
                        NewsPlugin, SkywatchPlugin, MetroNorthPlugin)
}

__all__ = ["Plugin", "REGISTRY", "run_watch", "to_grid", "to_message"]
