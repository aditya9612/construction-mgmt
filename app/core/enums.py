from enum import Enum


class InvoiceStatus(str, Enum):
    PENDING = "pending"
    PARTIAL = "partial"
    PAID = "paid"
    CANCELLED = "CANCELLED"


class VendorBillStatus(str, Enum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    PARTIAL = "PARTIAL"
    PAID = "PAID"
    REJECTED = "REJECTED"


class AccountType(str, Enum):
    ASSET = "asset"
    LIABILITY = "liability"
    INCOME = "income"
    EXPENSE = "expense"
    EQUITY = "equity"


class PaymentMode(str, Enum):
    CASH = "Cash"
    BANK_TRANSFER = "BankTransfer"
    CHEQUE = "Cheque"
    UPI = "UPI"
    ADJUSTMENT = "Adjustment"


class PayrollStatus(str, Enum):
    DRAFT = "Draft"
    LOCKED = "Locked"
    PENDING = "Pending"
    PAID = "Paid"
    PARTIAL = "Partial"


class LabourStatus(str, Enum):
    ACTIVE = "Active"
    INACTIVE = "Inactive"


class OTPolicyType(str, Enum):
    MULTIPLIER = "Multiplier"
    FIXED_RATE = "FixedRate"


class SkillType(str, Enum):
    SKILLED = "Skilled"
    SEMI_SKILLED = "SemiSkilled"
    UNSKILLED = "Unskilled"


class TransactionType(str, Enum):
    PURCHASE = "PURCHASE"
    USAGE = "USAGE"
    ADJUSTMENT = "ADJUSTMENT"
    TRANSFER_IN = "TRANSFER_IN"
    TRANSFER_OUT = "TRANSFER_OUT"
    RETURN = "RETURN"


class PettyCashTransactionType(str, Enum):
    CASH_IN = "CASH_IN"
    CASH_OUT = "CASH_OUT"
    USAGE = "USAGE"
    TRANSFER_IN = "TRANSFER_IN"
    TRANSFER_OUT = "TRANSFER_OUT"
    ADJUSTMENT = "ADJUSTMENT"
    ISSUE = "ISSUE"


class IssueType(str, Enum):
    SYSTEM = "SYSTEM"
    SITE = "SITE"
    DAMAGE = "DAMAGE"
    LOSS = "LOSS"
    VENDOR = "VENDOR"
    TRANSFER = "TRANSFER"
    ADJUSTMENT = "ADJUSTMENT"
    PURCHASE = "PURCHASE"


class RateType(str, Enum):
    FIXED = "FIXED"
    PER_UNIT = "PER_UNIT"
    PER_KG = "PER_KG"
    PER_TON = "PER_TON"
    PER_BAG = "PER_BAG"


class TransferStatus(str, Enum):
    PENDING = "PENDING"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


class PurchaseStatus(str, Enum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class AttendanceStatus(str, Enum):
    PRESENT = "present"
    ABSENT = "absent"
    HALF_DAY = "half_day"


class ProjectStatus(str, Enum):
    PLANNED = "PLANNED"
    ONGOING = "ONGOING"
    COMPLETED = "COMPLETED"
    ON_HOLD = "ON_HOLD"
    DELAYED = "DELAYED"
    CANCELLED = "CANCELLED"


class IssuePriority(str, Enum):
    LOW = "Low"
    MEDIUM = "Medium"
    HIGH = "High"
    CRITICAL = "Critical"


class IssueStatus(str, Enum):
    OPEN = "Open"
    CLOSED = "Closed"


class TaskStatus(str, Enum):
    PLANNED = "Planned"
    IN_PROGRESS = "In Progress"
    COMPLETED = "Completed"
    CANCELLED = "Cancelled"


# reuse existing enum
TaskPriority = IssuePriority


PRIORITY_MAP = {
    1: TaskPriority.LOW,
    2: TaskPriority.MEDIUM,
    3: TaskPriority.HIGH,
    4: TaskPriority.CRITICAL,
}

REVERSE_PRIORITY_MAP = {
    TaskPriority.LOW: 1,
    TaskPriority.MEDIUM: 2,
    TaskPriority.HIGH: 3,
    TaskPriority.CRITICAL: 4,
}


class MilestoneStatus(str, Enum):
    PLANNED = "Planned"
    IN_PROGRESS = "In Progress"
    COMPLETED = "Completed"
    DELAYED = "Delayed"


class WeatherType(str, Enum):
    SUNNY = "Sunny"
    RAINY = "Rainy"
    CLOUDY = "Cloudy"
    WINDY = "Windy"


class IssueCategory(str, Enum):
    MATERIAL = "Material"
    SAFETY = "Safety"
    DELAY = "Delay"


class SiteRequestStatus(str, Enum):
    PENDING = "Pending"
    APPROVED = "Approved"
    REJECTED = "Rejected"
    CONVERTED = "Converted"
    FULFILLED = "Fulfilled"


class SiteRequestType(str, Enum):
    MATERIAL = "Material"
    LABOUR = "Labour"
    EQUIPMENT = "Equipment"
    WORK = "Work"  # optional: keep only if you have generic work requests


class QCStatus(str, Enum):
    PASS = "Pass"
    FAIL = "Fail"


class SafetyChecklistStatus(str, Enum):
    PENDING = "pending"
    COMPLETED = "completed"
    FAILED = "failed"


class EquipmentCondition(str, Enum):
    GOOD = "GOOD"
    REPAIR = "REPAIR"
    DAMAGED = "DAMAGED"
    MAINTENANCE = "MAINTENANCE"


class EquipmentStatus(str, Enum):
    AVAILABLE = "AVAILABLE"
    IN_PROJECT = "IN_PROJECT"
    IDLE = "IDLE"
    RENTED = "RENTED"
    MAINTENANCE = "MAINTENANCE"
    DAMAGED = "DAMAGED"
    INSPECTION_PENDING = "INSPECTION_PENDING"


class AlertType(str, Enum):
    LOW_STOCK = "LOW_STOCK"


class WorkActivityStatus(str, Enum):
    ON_TRACK = "ON_TRACK"
    DELAY = "DELAY"
    COMPLETED = "COMPLETED"
    NOT_STARTED = "NOT_STARTED"


class DocumentStatus(str, Enum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    UNDER_REVIEW = "UNDER_REVIEW"


class MeasurementStatus(str, Enum):
    DRAFT = "DRAFT"
    SUBMITTED = "SUBMITTED"
    VERIFIED = "VERIFIED"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    BILLED = "BILLED"


class ChecklistStatus(str, Enum):
    DONE = "DONE"
    PENDING = "PENDING"


class InvoiceSourceType(str, Enum):
    QUOTATION = "quotation"
    MEASUREMENT = "measurement"
    MANUAL = "manual"


class InvoiceType(str, Enum):
    OWNER = "owner"
    LABOUR = "labour"
    MATERIAL = "material"
    CONTRACTOR = "contractor"
    EQUIPMENT = "equipment"
    RENTAL = "rental"


class ProjectType(str, Enum):
    RESIDENTIAL = "RESIDENTIAL"
    COMMERCIAL = "COMMERCIAL"
    INDUSTRIAL = "INDUSTRIAL"
    ROAD = "ROAD"
    BRIDGE = "BRIDGE"
    INTERIOR = "INTERIOR"
    VILLA = "VILLA"
    APARTMENT = "APARTMENT"
    TOWNSHIP = "TOWNSHIP"
    RENOVATION = "RENOVATION"


class LocationType(str, Enum):
    URBAN = "URBAN"
    RURAL = "RURAL"
    SEMI_URBAN = "SEMI_URBAN"
    HIGHWAY = "HIGHWAY"
    REMOTE = "REMOTE"
    INDUSTRIAL_ZONE = "INDUSTRIAL_ZONE"


class VoiceLanguage(str, Enum):
    AUTO = "auto"
    MARATHI = "mr"
    HINDI = "hi"
    ENGLISH = "en"


class OwnerTransactionType(str, Enum):
    CREDIT = "credit"
    DEBIT = "debit"


class OwnerReferenceType(str, Enum):
    EXPENSE = "expense"
    MATERIAL = "material"
    INVOICE = "invoice"
    PAYROLL = "payroll"
    LABOUR = "labour"
    ADVANCE = "advance"
    CONTRACTOR = "contractor"
    RA_BILL = "ra_bill"


class PaymentMethod(str, Enum):
    CASH = "CASH"
    CHEQUE = "CHEQUE"
    NEFT = "NEFT"
    RTGS = "RTGS"
    UPI = "UPI"
    ONLINE = "ONLINE"


class PaymentStatus(str, Enum):
    VERIFICATION_PENDING = "VERIFICATION_PENDING"
    PENDING = "PENDING"
    SUCCESS = "SUCCESS"
    REJECTED = "REJECTED"
    FAILED = "FAILED"


class PurchaseType(str, Enum):
    NEW = "NEW"
    USED = "USED"
    RENT = "RENT"
    SPARE_PART = "SPARE_PART"

class WagePeriodType(str, Enum):
    DAILY = 'Daily'
    WEEKLY = 'Weekly'
    MONTHLY = 'Monthly'

class RentalBillingMode(str, Enum):
    PER_DAY = "PER_DAY"
    PER_WEEK = "PER_WEEK"
    PER_MONTH = "PER_MONTH"
    PER_HOUR = "PER_HOUR"
    LUMP_SUM = "LUMP_SUM"
