````markdown
# 🚕 Taxi Service

**Сервис заказа такси на Spring Boot** — микросервисная платформа для управления поездками, пользователями и уведомлениями.

[![Spring Boot](https://img.shields.io/badge/Spring%20Boot-3.x-brightgreen)](https://spring.io/projects/spring-boot)
[![Docker](https://img.shields.io/badge/docker-ready-blue)](https://www.docker.com/)

---

## 🧱 Архитектурa

```mermaid
graph TD
    U[User Service<br/>:8081] -->|REST| T[Trip Service<br/>:8082]
    T -->|REST| U
    T -->|AMQP| N[Notification Worker<br/>:8083]
    U --> DB1[(PostgreSQL)]
    T --> DB2[(PostgreSQL)]
    N --> R[(Redis)]
    U --> R
    T --> R
```
````

Сервис разбит на четыре независимых компонента:

| Сервис                | Порт | Назначение                                             |
| --------------------- | ---- | ------------------------------------------------------ |
| `user-service`        | 8081 | Управление пассажирами, водителями, аутентификация     |
| `trip-service`        | 8082 | Обработка поездок, статусов, рейтингов и статистики    |
| `notification-worker` | 8083 | Фоновые задачи уведомлений и воркеры обработки событий |
| **Infra**             |      | PostgreSQL, Redis, RabbitMQ                            |

---

## ⚙️ Инфраструктура

| Компонент  | Основной порт | Интерфейс управления     |
| ---------- | ------------- | ------------------------ |
| PostgreSQL | `5433`        | —                        |
| Redis      | `6379`        | —                        |
| RabbitMQ   | `5672`        | `http://localhost:15672` |

---

## 🚀 Быстрый старт

```bash
# Клонирование репозитория
git clone https://github.com/your-org/taxi-service.git
cd taxi-service

# Сборка и запуск всех сервисов
docker compose up --build
```

После запуска проверьте работоспособность:

```bash
curl http://localhost:8081/actuator/health
curl http://localhost:8082/actuator/health
curl http://localhost:8083/actuator/health
```

---

## 📦 Сервисы и API

### 🔹 User Service — `http://localhost:8081`

Работа с профилями пользователей и водителей.

#### Публичные эндпоинты

| Метод   | Путь                   | Описание                                         |
| ------- | ---------------------- | ------------------------------------------------ |
| `POST`  | `/auth/register`       | Регистрация (`PASSENGER`, `DRIVER`)              |
| `POST`  | `/auth/login`          | Аутентификация и получение токена                |
| `GET`   | `/passengers/{id}`     | Получение профиля пассажира                      |
| `PATCH` | `/passengers/{id}`     | Обновление профиля пассажира                     |
| `GET`   | `/drivers/{id}`        | Получение профиля водителя                       |
| `PATCH` | `/drivers/{id}`        | Обновление профиля водителя                      |
| `PATCH` | `/drivers/{id}/status` | Статус водителя (`AVAILABLE`, `BUSY`, `OFFLINE`) |

#### Внутренние эндпоинты (межсервисное взаимодействие)

| Метод   | Путь                               | Описание                                              |
| ------- | ---------------------------------- | ----------------------------------------------------- |
| `GET`   | `/internal/passengers/{id}/exists` | Проверка существования пассажира                      |
| `GET`   | `/internal/drivers/available`      | Список свободных водителей                            |
| `POST`  | `/internal/drivers/assign`         | Атомарное назначение (`pessimistic lock` + `LIMIT 1`) |
| `PATCH` | `/internal/drivers/{id}/status`    | Изменение статуса водителя                            |

---

### 🔹 Trip Service — `http://localhost:8082`

Управление жизненным циклом поездки.

| Метод   | Путь                       | Описание                                   |
| ------- | -------------------------- | ------------------------------------------ |
| `POST`  | `/trips`                   | Создание поездки (автоназначение водителя) |
| `GET`   | `/trips/{id}`              | Детали поездки                             |
| `GET`   | `/trips?passenger_id={id}` | История поездок пассажира                  |
| `PATCH` | `/trips/{id}/status`       | Изменение статуса поездки                  |
| `POST`  | `/trips/{id}/rate`         | Оценка поездки (1–5)                       |
| `GET`   | `/trips/stats`             | Статистика за день (средняя цена и т. д.)  |

---

### 🔹 Notification Worker — `http://localhost:8083`

Асинхронная обработка уведомлений.

| Метод  | Путь                          | Описание                          |
| ------ | ----------------------------- | --------------------------------- |
| `POST` | `/notifications`              | Создать задачу на уведомление     |
| `GET`  | `/notifications?trip_id={id}` | Уведомления по конкретной поездке |

---

## 🛠 Используемые технологии

- **Java 17 + Spring Boot 3**
- **Spring Data JPA, Spring Security, Spring AMQP**
- **PostgreSQL 15**
- **Redis 7**
- **RabbitMQ 3**
- **Docker Compose**
- **Resilience4j / Feign** (для межсервисных вызовов)

---

## 📂 Структура проекта

```
taxi-service/
├── user-service/
├── trip-service/
├── notification-worker/
├── docker-compose.yml
└── README.md
```

---
