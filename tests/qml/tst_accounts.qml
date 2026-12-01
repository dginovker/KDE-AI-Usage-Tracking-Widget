import QtQuick
import QtTest
import "../../plasmoid/contents/ui"

TestCase {
    id: testCase
    name: "AccountSelector"
    when: windowShown
    width: 460; height: 800
    visible: true
    ProviderPanel {
        id: panel
        width: 440
        title: "Claude"
        selectedAccount: "a@example.com"
        provider: ({accounts: ["a@example.com", "b@example.com"], account: "a@example.com"})
    }
    SignalSpy { id: selection; target: panel; signalName: "accountSelected" }
    function init() {
        panel.selectedAccount = "a@example.com";
        panel.provider = {accounts: ["a@example.com", "b@example.com"], account: "a@example.com"};
        selection.clear();
    }
    function test_accountDropdown() {
        const combo = findChild(panel, "accountSelector");
        verify(combo !== null);
        compare(combo.count, 2);
        compare(combo.currentText, "a@example.com");
        combo.forceActiveFocus();
        keyClick(Qt.Key_Down);
        compare(selection.count, 1);
        compare(selection.signalArguments[0][0], "b@example.com");
        panel.selectedAccount = "b@example.com";
        compare(combo.currentIndex, 1);
        panel.provider = {accounts: ["a@example.com", "b@example.com"], account: "b@example.com"};
        verify(combo.enabled);
        keyClick(Qt.Key_Up);
        compare(selection.count, 2);
        compare(selection.signalArguments[1][0], "a@example.com");
        panel.provider = {};
        verify(!combo.visible);
    }
    function test_missingQuotaShowsSelectedAccountError() {
        const error = findChild(panel, "quotaError");
        const gauge = findChild(panel, "quotaGauge");
        panel.provider = {accounts: ["a@example.com", "b@example.com"], account: "a@example.com",
                          available: false, error: "Claude: sign in required"};
        verify(error.visible);
        compare(error.text, "Claude: sign in required");
        verify(!gauge.visible);
        verify(findChild(panel, "accountSelector").enabled);
        panel.provider = {available: true, weekly: {used: 42}};
        verify(!error.visible);
        verify(gauge.visible);
        compare(gauge.percent, 42);
    }
    function test_piAccountLabel() {
        const label = findChild(panel, "piAccount");
        verify(!label.visible);
        panel.piAccount = "a@example.com";
        verify(label.visible);
        compare(label.text, "Pi uses: a@example.com");
        panel.piAccount = "";
    }
    function test_claudeQuotaRows_data() {
        return [{tag: "weekly only", current: null}, {tag: "5h exhausted", current: 100}];
    }
    function test_claudeQuotaRows(row) {
        const current = {used: row.current, reset_label: "Resets today 18:19"};
        const rows = [{title: "Week", data: {used: 42}}, {title: "Fable", data: {used: 12}}];
        if (row.current !== null) rows.unshift({title: "5h", data: current});
        panel.provider = {current: current, weekly: {used: 42}, rows: rows};
        let labels = [], gauge = null;
        function visit(item) {
            if (item.text !== undefined) labels.push(String(item.text));
            if (item.innerPercent !== undefined && item.centerText !== undefined) gauge = item;
            for (let i = 0; i < item.children.length; i++) visit(item.children[i]);
        }
        wait(0);
        visit(panel);
        verify(labels.indexOf("Week") >= 0);
        verify(labels.indexOf("Fable") >= 0);
        compare(labels.includes("5h"), row.current !== null);
        compare(labels.includes("100% used"), row.current !== null);
        compare(labels.includes("Resets today 18:19"), row.current !== null);
        verify(gauge !== null);
        compare(gauge.percent, 42);
        compare(gauge.innerPercent, row.current === null ? -1 : row.current);
    }
}
