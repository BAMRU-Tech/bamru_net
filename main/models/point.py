"""What outside services answered about a point on the map, asked once for the whole site and kept as each
service gave it: the county the point is in and those near it (main.lib.county), and its elevation
(main.lib.elevation). Anything worked out from an answer, such as a state's letters or an altitude band, is
worked out again each time it is shown."""
from decimal import Decimal

from django.db import models

from .base import BaseModel

PLACES = Decimal('0.00001')         # a point is kept to 5 decimals of a degree, about a metre


class County(BaseModel):
    """A county or county equivalent, as the Census Bureau's county lines name it."""
    fips = models.CharField(max_length=5, unique=True,
                            help_text="The five-digit FIPS code: the state's two digits, then the county's three.")
    name = models.CharField(max_length=120, help_text='As the county lines name it, without "County", such as Tuolumne.')

    class Meta:
        ordering = ['fips']
        verbose_name_plural = 'counties'

    def __str__(self):
        return '{} ({})'.format(self.name, self.fips)


class PointLookup(BaseModel):
    """The services' answers for one point, which any number of events may share. Each answer has a time it
    was asked at; with none, the service hasn't answered for this point yet."""
    lat = models.DecimalField(max_digits=7, decimal_places=5)
    lon = models.DecimalField(max_digits=8, decimal_places=5)
    county = models.ForeignKey(County, null=True, blank=True, on_delete=models.PROTECT, related_name='points_inside',
                               help_text='The county the point is in; none offshore or beyond the US.')
    counties_near = models.ManyToManyField(County, blank=True, related_name='points_near',
                                           help_text='Each county within near_miles of the point, its own included.')
    near_miles = models.FloatField(null=True, blank=True,
                                   help_text='The distance counties_near was asked for: the site setting at the time.')
    counties_asked_at = models.DateTimeField(null=True, blank=True)
    elevation_feet = models.FloatField(null=True, blank=True,
                                       help_text="USGS's answer, which is -1000000 outside the US and 0 off land.")
    elevation_asked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['lat', 'lon'], name='one_lookup_per_point')]

    def __str__(self):
        return '{}, {}'.format(self.lat, self.lon)

    @staticmethod
    def key(lat, lon):
        """The point as its row keeps it."""
        return {'lat': Decimal(str(lat)).quantize(PLACES), 'lon': Decimal(str(lon)).quantize(PLACES)}

    @classmethod
    def at(cls, lat, lon):
        """The point's row, or None."""
        return cls.objects.filter(**cls.key(lat, lon)).first()

    @classmethod
    def store(cls, lat, lon, **fields):
        """Saves these fields in the point's row, making the row if it has none. The row is locked while it is
        saved, and only these fields are written, so another fetch saving the row's other fields loses nothing."""
        return cls.objects.update_or_create(defaults=fields, **cls.key(lat, lon))[0]
