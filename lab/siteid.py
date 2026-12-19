"""What identifies a provisioned site. Runtime-only fields of the descriptor (staging flag, database socket)
change over a site's life and must never decide whether a marker or a snapshot belongs to the site."""
IDENTITY = ('linux_user', 'site', 'domain', 'database', 'app', 'backend', 'socket', 'volume')


def identity(site):
    return {key: site[key] for key in IDENTITY}


def same(stored, site):
    """True when `stored` (a marker or snapshot descriptor) names the same site. Missing keys never match."""
    return all(key in stored for key in IDENTITY) and identity(stored) == identity(site)
