# Architecture

System-level design documents for BarberOS.

## Customer delivery exception

[ADR-012: Customer Expo native delivery exception](../adr/ADR-012-customer-expo-native-delivery-exception.md)
records the operator-approved Customer frontend platform override: React Native
and Expo, Android-first, with `frontend/customer-mobile` canonical. Admin and
Barber Workspace remain React/Vite web/PWA. Only the Customer delivery-platform
clauses supersede the master PDF; backend, tenancy, auth, booking, and payment
constraints remain unchanged.

## Contents

- Modular Django backend architecture
- Multi-tenancy strategy
- Customer React Native/Expo and Admin React/Vite web/PWA delivery
- Docker Compose and Kubernetes deployment models
- Infrastructure as Code decisions
