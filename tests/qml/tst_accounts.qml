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
    function test_weeklyOnlyClaude() {
        panel.provider = {current: {used: null}, weekly: {used: 42}, rows: [
            {title: "Week", data: {used: 42}}, {title: "Fable", data: {used: 12}}
        ]};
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
        compare(labels.indexOf("5h"), -1);
        verify(gauge !== null);
        compare(gauge.percent, 42);
        compare(gauge.innerPercent, -1);
    }
}
