# The demand agent for AgentCore Runtime: dev's pipeline image, this commit's agent code, another start command.
# Lambda can run the same image: it is told to start the old way (infra/agentcore_trial/lambda.tf).
ARG BASE
FROM ${BASE}
COPY demand_agent ${LAMBDA_TASK_ROOT}/demand_agent
EXPOSE 9000
ENTRYPOINT ["python", "-m", "demand_agent.agentcore"]
CMD []
