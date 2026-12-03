import hashlib
import json

from django.core.serializers.json import DjangoJSONEncoder


def compute_key_hash(key_data: dict) -> str:
    payload = json.dumps(key_data, sort_keys=True, ensure_ascii=False, separators=(",", ":"), cls=DjangoJSONEncoder)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def build_key_data(catalog, data: dict) -> dict:
    key_codes = list(catalog.columns.filter(is_key=True).values_list("code", flat=True))
    return {code: data.get(code) for code in key_codes}