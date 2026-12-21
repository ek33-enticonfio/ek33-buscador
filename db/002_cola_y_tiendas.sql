-- EK33 Buscador - migracion 002 (21-dic-2026)
-- 1) Cola de paginas por visitar (para tiendas que se leen por sitemap).
--    Permite repartir una tienda grande en varias noches y seguir donde quedo.
-- 2) Datos por tienda que usa el calculo.

create table if not exists cola_urls (
  id            bigserial primary key,
  tienda_id     int not null references tiendas(id),
  url           text not null,
  lastmod       timestamptz,          -- fecha de cambio que da el sitemap
  ultima_visita timestamptz,          -- null = nunca visitada
  estado        text,                 -- ok / no_producto / error / excluido
  unique (tienda_id, url)
);
create index if not exists cola_urls_pendientes on cola_urls (tienda_id, ultima_visita nulls first);
alter table cola_urls enable row level security;

alter table tiendas add column if not exists cobra_impuesto boolean not null default true;  -- 7 % si no acepta el certificado de reventa FL
alter table tiendas add column if not exists excluir_comida_medicina boolean not null default false;
alter table tiendas add column if not exists paginas_por_noche int not null default 600;

update tiendas set excluir_comida_medicina = true where nombre = 'Valley Vet';
update tiendas set fuente = 'sitemap', notas = 'Fase 1. Sitemap https://www.valleyvet.com/xmlsitemap.php; robots.txt permite paginas de producto. Saltar farmacia, medicinas y alimento.'
  where nombre = 'Valley Vet';
update tiendas set notas = 'Fase 1. Solo por archivo de afiliados (CJ). La web tiene proteccion anti-robots (DataDome): no se lee la web.'
  where nombre = 'Zoro';

-- Comision en dolares por unidad (la API de comisiones da $, no %)
alter table amazon_productos add column if not exists comision numeric(10,2);

-- Vista para revisar rapido lo que va llegando
create or replace view resumen_tiendas with (security_invoker = true) as
select t.nombre,
       count(distinct p.id)                                   as productos,
       count(distinct p.id) filter (where p.upc is not null)  as con_upc,
       count(distinct c.id) filter (where c.ultima_visita is null) as paginas_pendientes,
       max(pr.fecha)                                          as ultimo_precio
from tiendas t
left join productos_tienda p on p.tienda_id = t.id
left join precios_tienda pr on pr.producto_tienda_id = p.id
left join cola_urls c on c.tienda_id = t.id
group by t.nombre;
