class RecordingAlerts:
    def __init__(self):
        self.raised = []

    def raise_alert(self, discrepancy):
        self.raised.append(discrepancy)
