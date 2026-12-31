-- The made-up shop as it is today.
create table customers (id bigint primary key, email varchar(100) not null, city text);
create table orders (id int primary key, customer_id bigint, status varchar(20), total numeric(10,2), note text, placed_at timestamptz not null);
create index orders_status on orders (status);
