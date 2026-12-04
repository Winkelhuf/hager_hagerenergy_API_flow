"""Einrichtung: Client-ID/Secret aus dem Kundenportal, dann Anlage auswählen."""
from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import HagerEnergyApi
from .const import CONF_CLIENT_ID, CONF_CLIENT_SECRET, CONF_INSTALLATION_ID, DOMAIN, PORTAL_URL
from .errors import HagerApiAuthError, HagerApiError
from .parse import installation_label

_LOGGER = logging.getLogger(__name__)

_SECRET = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="off"))


class HagerEnergyConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._creds: dict[str, str] = {}
        self._installations: dict[str, dict[str, Any]] = {}

    async def _validate(self, client_id: str, secret: str) -> tuple[dict[str, str], list[dict[str, Any]]]:
        api = HagerEnergyApi(async_get_clientsession(self.hass), client_id, secret)
        try:
            await api.async_validate()
            return {}, await api.async_get_installations()
        except HagerApiAuthError as err:
            _LOGGER.warning("Hager Energy API: Anmeldung abgelehnt: %s", err)
            return {"base": "invalid_auth"}, []
        except HagerApiError as err:
            _LOGGER.warning("Hager Energy API nicht erreichbar: %s", err)
            return {"base": "cannot_connect"}, []

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            client_id = user_input[CONF_CLIENT_ID].strip()
            secret = user_input[CONF_CLIENT_SECRET].strip()
            errors, installations = await self._validate(client_id, secret)
            if not errors:
                # bereits eingerichtete Anlagen ausblenden
                configured = {e.unique_id for e in self._async_current_entries()}
                self._installations = {
                    str(i["id"]): i for i in installations if str(i["id"]) not in configured
                }
                self._creds = {CONF_CLIENT_ID: client_id, CONF_CLIENT_SECRET: secret}
                if not installations:
                    errors["base"] = "no_installations"
                elif not self._installations:
                    return self.async_abort(reason="already_configured")
                elif len(self._installations) == 1:
                    return await self._create(next(iter(self._installations)))
                else:
                    return await self.async_step_installation()
        schema = vol.Schema({vol.Required(CONF_CLIENT_ID): str, vol.Required(CONF_CLIENT_SECRET): _SECRET})
        return self.async_show_form(
            step_id="user", data_schema=schema, errors=errors, description_placeholders={"portal": PORTAL_URL}
        )

    async def async_step_installation(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return await self._create(user_input[CONF_INSTALLATION_ID])
        options = [SelectOptionDict(value=k, label=installation_label(v)) for k, v in self._installations.items()]
        schema = vol.Schema(
            {
                vol.Required(CONF_INSTALLATION_ID): SelectSelector(
                    SelectSelectorConfig(options=options, mode=SelectSelectorMode.LIST)
                )
            }
        )
        return self.async_show_form(step_id="installation", data_schema=schema)

    async def _create(self, inst_id: str) -> ConfigFlowResult:
        await self.async_set_unique_id(inst_id)
        self._abort_if_unique_id_configured()
        inst = self._installations.get(inst_id, {})
        title = (inst.get("name") or "").strip() or f"Hager Energy {inst_id}"
        return self.async_create_entry(title=title, data={**self._creds, CONF_INSTALLATION_ID: int(inst_id)})

    # ------------------------------------------------------------------ Reauth

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            client_id = user_input[CONF_CLIENT_ID].strip()
            secret = user_input[CONF_CLIENT_SECRET].strip()
            errors, installations = await self._validate(client_id, secret)
            if not errors and str(entry.data[CONF_INSTALLATION_ID]) not in {str(i["id"]) for i in installations}:
                errors["base"] = "installation_not_accessible"
            if not errors:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_CLIENT_ID: client_id, CONF_CLIENT_SECRET: secret}
                )
        schema = vol.Schema(
            {
                vol.Required(CONF_CLIENT_ID, default=entry.data.get(CONF_CLIENT_ID, "")): str,
                vol.Required(CONF_CLIENT_SECRET): _SECRET,
            }
        )
        return self.async_show_form(
            step_id="reauth_confirm", data_schema=schema, errors=errors, description_placeholders={"portal": PORTAL_URL}
        )
