from abc import ABC, abstractmethod


class SMSAdapter(ABC):
    @abstractmethod
    def send_sms(self, mobile: str, message: str) -> bool:
        """Send SMS notification when an optional gateway is configured."""


class WhatsAppAdapter(ABC):
    @abstractmethod
    def send_whatsapp(self, mobile: str, template_name: str, params: list[str]) -> bool:
        """Send WhatsApp template message when an optional gateway is configured."""


class NullSMSAdapter(SMSAdapter):
    def send_sms(self, mobile: str, message: str) -> bool:
        return False


class NullWhatsAppAdapter(WhatsAppAdapter):
    def send_whatsapp(self, mobile: str, template_name: str, params: list[str]) -> bool:
        return False
