-- EK33 Buscador - esquema de la base de datos (Supabase / Postgres)
-- Fase 1: Zoro y Valley Vet. Todas las tablas quedan con RLS activado:
-- solo el programa (con la llave de servicio) puede leer y escribir.

-- Tiendas que revisa el Buscador
create table if not exists tiendas (
  id            serial primary key,
  nombre        text not null unique,          -- "Zoro", "Valley Vet"
  nicho         text not null,                 -- "Herramientas", "Mascotas"
  fuente        text not null,                 -- "afiliados_cj", "sitemap", "api"
  url           text,
  activa        boolean not null default true,
  notas         text,
  creada        timestamptz not null default now()
);

-- Cada producto visto en una tienda
create table if not exists productos_tienda (
  id                bigserial primary key,
  tienda_id         int not null references tiendas(id),
  sku_tienda        text not null,
  url               text,
  titulo            text,
  marca             text,
  upc               text,                       -- sin ceros a la izquierda
  mpn               text,                       -- numero de parte del fabricante
  unidades_paquete  int default 1,
  categoria         text,
  excluido          boolean not null default false,   -- comida, medicina, etc.
  motivo_exclusion  text,
  primera_vez       timestamptz not null default now(),
  ultima_vez        timestamptz not null default now(),
  unique (tienda_id, sku_tienda)
);
create index if not exists productos_tienda_upc on productos_tienda (upc);

-- Historial de precios de la tienda (una fila por producto y dia)
create table if not exists precios_tienda (
  id                  bigserial primary key,
  producto_tienda_id  bigint not null references productos_tienda(id) on delete cascade,
  fecha               date not null default current_date,
  precio              numeric(10,2) not null,
  envio               numeric(10,2) default 0,
  en_stock            boolean,
  en_liquidacion      boolean default false,
  unique (producto_tienda_id, fecha)
);

-- Datos de Amazon (primer filtro, API de Amazon / SP-API)
create table if not exists amazon_productos (
  asin              text primary key,
  upc               text,
  titulo            text,
  marca             text,
  unidades_paquete  int,
  categoria         text,
  ranking           int,
  buy_box           numeric(10,2),
  vendedores        int,
  comision_pct      numeric(6,4),
  tarifa_fba        numeric(10,2),
  peso_lb           numeric(8,3),
  amazon_vende      boolean,
  actualizado       timestamptz not null default now()
);
create index if not exists amazon_productos_upc on amazon_productos (upc);

-- Historial de Keepa (segundo filtro, solo finalistas)
create table if not exists keepa_historial (
  id                bigserial primary key,
  asin              text not null references amazon_productos(asin) on delete cascade,
  fecha             date not null default current_date,
  bb_promedio_90    numeric(10,2),
  amazon_bb_pct_90  numeric(6,4),
  ganadores_bb_90   int,
  ventas_mes        int,
  unique (asin, fecha)
);

-- Pareo tienda <-> Amazon
create table if not exists coincidencias (
  id                  bigserial primary key,
  producto_tienda_id  bigint not null references productos_tienda(id) on delete cascade,
  asin                text not null references amazon_productos(asin) on delete cascade,
  metodo              text not null,              -- "upc" o "marca_mpn"
  paquete_ok          boolean,                    -- null = no se pudo confirmar (revision manual)
  unique (producto_tienda_id, asin)
);

-- Ganadores de cada noche (lo que va a la pestana "Agente - Comparador")
create table if not exists ganadores (
  id                  bigserial primary key,
  fecha               date not null default current_date,
  producto_tienda_id  bigint not null references productos_tienda(id),
  asin                text not null references amazon_productos(asin),
  precio_tienda       numeric(10,2),
  envio_tienda        numeric(10,2),
  costo_total         numeric(10,2),
  buy_box             numeric(10,2),
  bb_promedio_90      numeric(10,2),
  comision            numeric(10,2),
  tarifa_fba          numeric(10,2),
  ganancia_u          numeric(10,2),
  roi                 numeric(8,4),
  ventas_mes          int,
  vendedores          int,
  amazon_bb_pct_90    numeric(6,4),
  desbloqueado        text default 'por revisar', -- si / solicitar / por revisar
  riesgos             text,                       -- precio fuera de Amazon, hazmat, paquete dudoso
  enviado_a_hoja      boolean not null default false,
  unique (fecha, producto_tienda_id, asin)
);

-- Lo que Orlando no quiere volver a ver (espejo de "No volver a mostrar")
create table if not exists exclusiones (
  id        serial primary key,
  tipo      text not null,      -- "asin", "marca", "upc"
  valor     text not null,
  motivo    text,
  creada    timestamptz not null default now(),
  unique (tipo, valor)
);

-- Registro de cada corrida (para el resumen diario)
create table if not exists corridas (
  id                    bigserial primary key,
  inicio                timestamptz not null default now(),
  fin                   timestamptz,
  tienda_id             int references tiendas(id),
  productos_revisados   int default 0,
  pasaron_filtro_1      int default 0,
  pasaron_filtro_2      int default 0,
  ganadores             int default 0,
  errores               text
);

-- RLS en todas las tablas (sin politicas = solo la llave de servicio entra)
alter table tiendas           enable row level security;
alter table productos_tienda  enable row level security;
alter table precios_tienda    enable row level security;
alter table amazon_productos  enable row level security;
alter table keepa_historial   enable row level security;
alter table coincidencias     enable row level security;
alter table ganadores         enable row level security;
alter table exclusiones       enable row level security;
alter table corridas          enable row level security;

-- Tiendas de la fase 1
insert into tiendas (nombre, nicho, fuente, url, notas) values
  ('Zoro', 'Herramientas', 'afiliados_cj', 'https://www.zoro.com', 'Fase 1. Programa de afiliados en CJ; si no aprueban, busqueda por UPC despacio'),
  ('Valley Vet', 'Mascotas', 'sitemap', 'https://www.valleyvet.com', 'Fase 1. Saltar farmacia, medicinas y alimento')
on conflict (nombre) do nothing;
