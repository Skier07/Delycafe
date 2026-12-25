"""Verify a native delivery address without changing the order or adding a fee."""
import json
import re
from decimal import Decimal

import requests
from django.conf import settings


_HOUSE = re.compile(
    r'(.+?)(?:,\s*(?:(?:дом|д)\.?\s*)?|\s+(?:дом|д)\.?\s*)(\d[\w ./\-]*)',
    re.IGNORECASE,
)


def _text(value):
    return ' '.join(str(value or '').casefold().replace('ё', 'е').split())


def _locality(value):
    return re.sub(r'^(?:город|г|поселок|п)(?:\.\s*|\s+)', '', _text(value))


_ROAD_TYPES = {
    'улица': ('ул', 'улица'),
    'проспект': ('проспект', 'просп', 'пр-т', 'пр-кт'),
    'переулок': ('переулок', 'пер'),
    'бульвар': ('бульвар', 'бул', 'б-р'),
    'проезд': ('проезд', 'пр-д'),
    'шоссе': ('шоссе', 'ш'),
    'площадь': ('площадь', 'пл'),
    'набережная': ('набережная', 'наб'),
}


def _road(value):
    street = _text(value)
    for kind, aliases in _ROAD_TYPES.items():
        for alias in aliases:
            for prefix in (alias + ' ', alias + '. ', alias + '.'):
                if street.startswith(prefix):
                    return kind, street[len(prefix):].strip()
            if street.removesuffix('.').endswith(' ' + alias):
                return kind, street.removesuffix('.')[:-len(alias)].strip()
    return '', street


def _house(value):
    house = re.sub(r'^(?:дом|д)\.?\s*', '', _text(value))
    return re.sub(r'(?<=\d) (?=[а-яa-z]$)', '', house)


def _valid_coordinates(coords):
    if not isinstance(coords, dict):
        return False
    try:
        lat, lon = float(coords['Lat']), float(coords['Lon'])
    except (KeyError, ValueError, TypeError, OverflowError):
        return False
    return -90 <= lat <= 90 and -180 <= lon <= 180 and (lat, lon) != (0, 0)


def _checks(candidate, locality, street, house, *, allow_city):
    kind, name = _road(candidate.get('Street'))
    place = _locality(candidate.get('Locality'))
    city = _locality(candidate.get('City'))
    # Saby may put the municipality in Locality and the actual town in City.
    # Never substitute the parent city for an explicitly requested settlement.
    if allow_city and city:
        place_matches = city == locality and place not in ('татыш', 'промплощадка')
    else:
        place_matches = (place or city) == locality
    return {
        'address_present': bool(candidate.get('Address')),
        'coordinates_valid': _valid_coordinates(candidate.get('Coordinates')),
        'locality_matches': place_matches,
        'street_matches': name == street[1] and (not street[0] or kind == street[0]),
        'house_matches': _house(candidate.get('HouseNum')) == house,
    }


def _get(resource, token, params):
    response = requests.get(
        'https://api.sbis.ru/retail/delivery/' + resource,
        headers={'X-SBISAccessToken': token}, params=params,
        timeout=(2, 3), allow_redirects=False,
    )
    if response.status_code != 200:
        raise ValueError('Delivery request failed')
    data = response.json()
    if (not isinstance(data, dict) or data.get('error')
            or data.get('resultCode') not in (None, 0, '0')):
        raise ValueError('Invalid delivery response')
    return data


def verified_address(address, district, goods, fee, token, *, diagnostics=None):
    """Return JSON and a non-personal diagnostic code. Never guess a house."""
    locality = _locality(address.get('Locality'))
    parts = _HOUSE.fullmatch(address['Address'].strip())
    if not locality or not parts or not _road(parts[1])[1]:
        return None, 'incomplete_address'
    street, house = _road(parts[1]), _house(parts[2])
    allow_city = (
        locality == 'озерск'
        and district == getattr(settings, 'SABY_DELIVERY_DISTRICT_IDS', {}).get('ozersk')
    )
    params = {'address': f"{address['Locality']}, {address['Address']}"}
    details = {'AptNum': 'aptNum', 'Entrance': 'entrance', 'Floor': 'floor'}
    for field, key in details.items():
        if address.get(field):
            params[key] = str(address[field])

    try:
        suggestions = _get('suggested-address', token, params).get('addresses')
        if not isinstance(suggestions, list):
            return None, 'invalid_suggestions'
        if diagnostics is not None:
            diagnostics.update(candidate_count=len(suggestions), candidates=[])
        matches = []
        for row in suggestions:
            if not isinstance(row, dict) or not isinstance(row.get('addressJSON'), str):
                return None, 'invalid_suggestions'
            candidate = json.loads(row['addressJSON'])
            if not isinstance(candidate, dict):
                return None, 'invalid_suggestions'
            checks = _checks(candidate, locality, street, house, allow_city=allow_city)
            if diagnostics is not None and len(diagnostics['candidates']) < 5:
                kind, name = _road(candidate.get('Street'))
                diagnostics['candidates'].append({
                    **checks,
                    'city_matches': _locality(candidate.get('City')) == locality,
                    'street_name_matches': name == street[1],
                    'input_road_type': street[0] or 'unspecified',
                    'saby_road_type': kind or 'unspecified',
                    'house_present': bool(candidate.get('HouseNum')),
                    'coordinates_type': type(candidate.get('Coordinates')).__name__,
                })
            if all(checks.values()):
                matches.append((candidate, row['addressJSON']))
        if len(matches) != 1:
            return None, 'ambiguous' if matches else 'no_exact_match'

        chosen, normalized = matches[0]
        changed = False
        for field in details:
            original = str(address.get(field) or '')
            if str(chosen.get(field) or '') != original:
                chosen[field] = original
                changed = True
        if changed:
            normalized = json.dumps(chosen, ensure_ascii=False, allow_nan=False)
        quote = _get('cost', token, {
            'pointId': settings.SABY_POINT_ID, 'address': normalized, 'price': goods,
        })
        if quote.get('district') != district:
            return None, 'district_mismatch'
        cost = Decimal(str(quote.get('cost')))
        if not cost.is_finite() or cost != fee:
            return None, 'cost_mismatch'
        return normalized, 'verified'
    except (requests.RequestException, ValueError, ArithmeticError, RecursionError):
        # Exception messages can contain the address in the request URL.
        return None, 'lookup_failed'
