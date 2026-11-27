import math

EARTH_RADIUS_METERS = 6_371_000.0


def haversine_distance_meters(
    lat1: float,
    lon1: float,
    lat2: float,
    lon2: float,
) -> float:
    """Calculate great-circle distance in meters between two WGS84 coordinates."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)

    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2.0) ** 2
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    return round(EARTH_RADIUS_METERS * c, 2)


def validate_geofence(
    punch_lat: float,
    punch_lon: float,
    site_lat: float,
    site_lon: float,
    radius_meters: int,
) -> tuple[bool, float]:
    """Return (is_within_geofence, distance_meters)."""
    distance = haversine_distance_meters(punch_lat, punch_lon, site_lat, site_lon)
    return distance <= float(radius_meters), distance
