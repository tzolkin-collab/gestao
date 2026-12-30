from fastapi import APIRouter, Depends

from gestao.api import (
    actions,
    ai,
    ai_config,
    ai_customize,
    ai_schedules,
    ai_vault,
    app_keys,
    app_links,
    atom,
    browser,
    catalog,
    computer,
    connector,
    delegation,
    google,
    integrations,
    meet,
    modules,
    package_page,
    packages,
    panel,
    pc,
    preferences,
    previews,
    project_unity,
    records,
    sessions,
    setup,
    social,
    system,
    timeline,
    whatsapp,
    workbench,
)
from gestao.api.workbench import same_origin

router = APIRouter()
# Qualquer rota comum da API recusa pedido vindo de outro site aberto no navegador.
_same_origin = APIRouter(dependencies=[Depends(same_origin)])
_same_origin.include_router(catalog.router)
_same_origin.include_router(records.router)
_same_origin.include_router(system.router)
_same_origin.include_router(integrations.router)
_same_origin.include_router(modules.router)
_same_origin.include_router(preferences.router)
_same_origin.include_router(packages.router)
_same_origin.include_router(package_page.router)
_same_origin.include_router(app_links.router)
_same_origin.include_router(actions.router)
_same_origin.include_router(app_keys.router)
_same_origin.include_router(social.router)
_same_origin.include_router(google.router)
_same_origin.include_router(meet.router)
_same_origin.include_router(ai.router)
_same_origin.include_router(ai_vault.router)
_same_origin.include_router(ai_customize.router)
_same_origin.include_router(ai_config.router)
_same_origin.include_router(ai_schedules.router)
_same_origin.include_router(timeline.router)
_same_origin.include_router(project_unity.router)
_same_origin.include_router(workbench.router)
_same_origin.include_router(computer.router)
_same_origin.include_router(sessions.router)
_same_origin.include_router(setup.router)
_same_origin.include_router(delegation.router)
_same_origin.include_router(previews.router)
_same_origin.include_router(atom.router)
_same_origin.include_router(panel.router)
_same_origin.include_router(pc.router)
_same_origin.include_router(whatsapp.router)

router.include_router(_same_origin)
# Estas duas têm trava própria: a extensão manda Origin chrome-extension:// e o MCP
# vem marcado pelo túnel da nuvem.
router.include_router(browser.router)
router.include_router(connector.router)
