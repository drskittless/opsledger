# Cancellations

## 1. Scope

### 1.1 When an order is cancelled
An order that has not yet been delivered, whether still processing or in transit, is cancelled rather than returned.

## 2. Cancelling before delivery

### 2.1 Order not yet delivered
For an order not yet delivered, the shipment is cancelled and the full order total is refunded with no restocking fee.

Rule: CANCEL percent=0

### 2.2 Order of steps
The shipment is cancelled first and the refund is paid after. If the shipment cannot be cancelled, no payment is made and the case is escalated.

### 2.3 If the refund fails
If the refund definitely fails, the shipment is reinstated. While the outcome is unknown, the shipment stays cancelled.
