## Инцидент

- **ID:** {{ incident.id }}
- **Источник:** {{ incident.source }}
- **Сервис:** {{ incident.service }} ({{ incident.environment }})
- **Серьёзность:** {{ incident.severity }}
- **Статус:** {{ incident.status }}
- **Начало:** {{ incident.starts_at.isoformat() }}{% if incident.ends_at %}
- **Завершение:** {{ incident.ends_at.isoformat() }}{% endif %}
- **Краткое описание:** {{ incident.summary }}
{% if incident.description %}
**Описание:**
{{ incident.description }}
{% endif %}
{% if incident.labels %}
**Лейблы:** {% for k, v in incident.labels.items() %}`{{ k }}={{ v }}`{% if not loop.last %}, {% endif %}{% endfor %}
{% endif %}

## Контекст

### Логи (последние {{ logs|length }} строк)
{% if logs %}
```
{% for line in logs[:30] %}
{{ line.timestamp.isoformat() }} [{{ line.level or '?' }}] {{ line.line }}
{% endfor %}
```
{% if logs|length > 30 %}_(показаны 30 из {{ logs|length }})_{% endif %}
{% else %}
_Логи недоступны или отсутствуют за интервал._
{% endif %}

### Метрики ({{ metrics|length }} серий)
{% if metrics %}
{% for series in metrics %}
- **{{ series.metric }}** {% if series.labels %}({{ series.labels | tojson }}){% endif %}: {{ series.points | truncate_points }}
{% endfor %}
{% else %}
_Метрики недоступны или отсутствуют._
{% endif %}

### Релевантные runbook'и (RAG, top-{{ rag_chunks|length }})
{% if rag_chunks %}
{% for c in rag_chunks %}
**[{{ c.title }}]** ({{ c.source_path }} #chunk{{ c.chunk_index }}, similarity={{ '%.2f' % c.similarity }})
{{ c.content }}
---
{% endfor %}
{% else %}
_Релевантных runbook'ов не найдено._
{% endif %}

## Задача

Сгенерируй структурированный JSON-отчёт по схеме `IncidentReport`. Следуй инструкциям system-промпта. Если данных мало — снижай `overall_confidence`.
