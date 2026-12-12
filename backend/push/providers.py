from functools import lru_cache

import requests
from django.conf import settings


class SendError(Exception):
    """Only non-sensitive error categories may be persisted."""


@lru_cache(maxsize=1)
def _credentials(path):
    from google.oauth2.service_account import Credentials

    return Credentials.from_service_account_file(
        path, scopes=['https://www.googleapis.com/auth/firebase.messaging'],
    )


def endpoint(provider):
    if provider == 'rustore':
        if not settings.PUSH_RUSTORE_PROJECT or not settings.PUSH_RUSTORE_TOKEN:
            raise SendError('not_configured')
        project = settings.PUSH_RUSTORE_PROJECT
        return f'https://vkpns.rustore.ru/v1/projects/{project}/messages:send', settings.PUSH_RUSTORE_TOKEN

    if not settings.PUSH_FCM_CREDENTIALS:
        raise SendError('not_configured')
    try:
        from google.auth.transport.requests import Request

        credentials = _credentials(settings.PUSH_FCM_CREDENTIALS)
        if not credentials.valid:
            credentials.refresh(Request())
        return f'https://fcm.googleapis.com/v1/projects/{credentials.project_id}/messages:send', credentials.token
    except Exception:
        raise SendError('credentials_error') from None


def send(device, campaign, body, delivery_id):
    url, bearer = endpoint(device.provider)
    notification = {'title': campaign.title, 'body': body}
    if campaign.image:
        notification['image'] = campaign.image
    message = {
        'token': device.token,
        'notification': notification,
        'data': {'delivery_id': str(delivery_id)},
        'android': {'ttl': '3600s'},
    }
    if device.provider == 'fcm':
        message['android']['priority'] = 'HIGH'
        message['android']['notification'] = {'sound': 'default'}
        message['apns'] = {'payload': {'aps': {'sound': 'default'}}}
    try:
        response = requests.post(
            url, json={'message': message}, headers={'Authorization': f'Bearer {bearer}'},
            timeout=(4, 12), allow_redirects=False,
        )
    except requests.RequestException:
        raise SendError('unknown_result') from None
    if response.status_code != 200:
        if response.status_code == 404:
            try:
                details = response.json()['error']['details']
                if any(item.get('errorCode') == 'UNREGISTERED' for item in details):
                    raise SendError('unregistered')
            except (ValueError, KeyError, TypeError, AttributeError):
                pass
        raise SendError(f'http_{response.status_code}')
