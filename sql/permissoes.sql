/* Permissões mínimas do login do sistema no banco do ERP (exemplo, nomes de tabela genéricos).
   O sistema não cria procedure, trigger, job nem tabela no ERP. Troque <BANCO> e a senha antes de executar. */

USE [master];
CREATE LOGIN [pedidos_email] WITH PASSWORD = N'<TROCAR_SENHA_FORTE>', CHECK_POLICY = ON;
GO

USE [<BANCO>];
CREATE USER [pedidos_email] FOR LOGIN [pedidos_email];
GO

-- Leituras: histórico para o de-para, cadastros, frota, rastreador e painel de entregas
GRANT SELECT ON dbo.PROGRAMACAO_CARGA TO [pedidos_email];
GRANT SELECT ON dbo.ITEM_PROG_CARGA TO [pedidos_email];
GRANT SELECT ON dbo.CLIENTES TO [pedidos_email];
GRANT SELECT ON dbo.MUNICIPIOS TO [pedidos_email];
GRANT SELECT ON dbo.PRODUTOS TO [pedidos_email];
GRANT SELECT ON dbo.LINHAS TO [pedidos_email];
GRANT SELECT ON dbo.TIPOS_FROTA TO [pedidos_email];
GRANT SELECT ON dbo.PROGRAMACAO_VEICULO TO [pedidos_email];
GRANT SELECT ON dbo.ITEM_PROG_VEICULO TO [pedidos_email];
GRANT SELECT ON dbo.VINCULO_PC_PV TO [pedidos_email];
GRANT SELECT ON dbo.VEICULOS TO [pedidos_email];
GRANT SELECT ON dbo.MOTORISTAS TO [pedidos_email];
GRANT SELECT ON dbo.BASES TO [pedidos_email];
GRANT SELECT ON dbo.POSICOES_RASTREADOR TO [pedidos_email];
GRANT SELECT ON dbo.CURSOS_REALIZADOS TO [pedidos_email];
GRANT SELECT ON dbo.ORDENS_SERVICO TO [pedidos_email];
GRANT SELECT ON dbo.CONHECIMENTOS TO [pedidos_email];
GRANT SELECT ON dbo.FILIAIS TO [pedidos_email];
GRANT SELECT ON dbo.VW_PAINEL_ENTREGAS TO [pedidos_email];
GRANT SELECT ON dbo.FILA_ENVIO_BOT TO [pedidos_email];
GRANT SELECT ON dbo.CERCA TO [pedidos_email];
GRANT SELECT ON dbo.CERCA_PONTO TO [pedidos_email];

-- Gravação: programação de carga e, com placa, a programação de veículo (tudo numa transação)
GRANT INSERT ON dbo.PROGRAMACAO_CARGA TO [pedidos_email];
GRANT INSERT ON dbo.ITEM_PROG_CARGA TO [pedidos_email];
GRANT INSERT ON dbo.PROGRAMACAO_VEICULO TO [pedidos_email];
GRANT INSERT ON dbo.ITEM_PROG_VEICULO TO [pedidos_email];
GRANT INSERT ON dbo.VINCULO_ITEM_PV TO [pedidos_email];
GRANT INSERT ON dbo.VINCULO_PC_PV TO [pedidos_email];

-- Atualizações pontuais, só nas colunas usadas
GRANT UPDATE ON dbo.PROGRAMACAO_CARGA (ALOCADO, PLACA) TO [pedidos_email];
GRANT UPDATE ON dbo.PROGRAMACAO_VEICULO (AVISO_WPP, ALTERADO_EM, ALTERADO_POR) TO [pedidos_email];
GO
