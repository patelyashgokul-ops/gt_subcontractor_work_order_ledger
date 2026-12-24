import { Component, onMounted, onWillUnmount, proxy, useProps } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { _t } from "@web/core/l10n/translation";
import { useService } from "@web/core/utils/hooks";
import { formatMonetary, formatFloat } from "@web/views/fields/formatters";
import { standardActionServiceProps } from "@web/webclient/actions/action_plugin";

export class ControlCenter extends Component {
    static template = "gt_subcontractor_work_order_ledger.Center";
    props = useProps(standardActionServiceProps);

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notify = useService("notification");
        this.state = proxy({ loading: true, error: false, data: null, group: "project" });
        this.request = 0;
        this.filters = {};
        this.fields = { company: _t("Company"), currency: _t("Currency"), project: _t("Project"),
            vendor: _t("Subcontractor"), contract: _t("Agreement"), state: _t("Lifecycle") };
        this.metrics = { active: _t("Active subcontracts"), contracted: _t("Contracted"),
            certified: _t("Certified work"), protected: _t("Protected claims"),
            available: _t("Available for new claims"), net: _t("Net posted billing"),
            gap: _t("Protected but not net billed"), issues: _t("Open blockers") };
        this.tasks = { certificates: _t("Review certificates"), claims: _t("Review claims"),
            blocked: _t("Resolve blocked claims"), ready: _t("Ready to bill"),
            bills: _t("Review draft bills"), refunds: _t("Review draft credits") };
        this.bars = ["contracted", "certified", "protected", "net"];
        onMounted(() => this.load());
        onWillUnmount(() => ++this.request);
    }

    call(drill = null, row = null) {
        return this.orm.call("gt.swol.contract", "control_center", [{ ...this.filters }, drill, row]);
    }

    async load(filters = this.filters) {
        const request = ++this.request;
        this.filters = filters;
        Object.assign(this.state, { loading: true, error: false, data: null });
        try {
            const data = await this.call();
            if (request === this.request) {
                this.filters = data.filters;
                this.state.data = data;
            }
        } catch {
            if (request === this.request) {
                this.state.error = true;
            }
        } finally {
            if (request === this.request) {
                this.state.loading = false;
            }
        }
    }

    change(key, value) {
        const filters = key === "company" ? {} : key === "currency" ?
            { company: this.filters.company } : { ...this.filters };
        if (value) {
            filters[key] = key === "state" ? value : Number(value);
        } else {
            delete filters[key];
        }
        return this.load(filters);
    }

    async open(key, row = null) {
        const request = this.request;
        try {
            const action = await this.call(key, row);
            if (request === this.request) {
                await this.action.doAction(action);
            }
        } catch {
            this.notify.add(_t("Cannot open this selection. Check access and refresh."), { type: "warning" });
        }
    }

    target(key) {
        if (key === "net" && this.state.data.native) {
            return "net";
        }
        return ["active", "issues"].includes(key) ? key : "packages";
    }

    money(value) {
        return formatMonetary(value, { currencyId: this.filters.currency });
    }

    number(value) {
        return formatFloat(value, { digits: [16, 2] });
    }

    width(key) {
        const totals = this.state.data.totals;
        const scale = Math.max(...this.bars.map(k => Math.abs(totals[k])));
        return "width:" + (scale ? Math.abs(totals[key]) * 100 / scale : 0) + "%";
    }
}
registry.category("actions").add("gt_swol_center", ControlCenter);
