"""All scenarios, in the order in which they are listed."""

from kubefix.scenario import Scenario
from kubefix.scenarios import (
    api_stale,
    catalog_unavailable,
    flags_missing,
    orders_timeout,
    payments_stuck,
    report_crashes,
    search_restarts,
    shop_deploy_blocked,
    site_404,
    uploads_down,
)

SCENARIOS: dict[str, Scenario] = {
    module.SCENARIO.id: module.SCENARIO
    for module in (
        catalog_unavailable,
        orders_timeout,
        flags_missing,
        search_restarts,
        report_crashes,
        uploads_down,
        site_404,
        payments_stuck,
        api_stale,
        shop_deploy_blocked,
    )
}
